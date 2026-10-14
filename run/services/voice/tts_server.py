"""미니에서 따로 도는 데비·마를렌 목소리 서버(Qwen3-TTS 파인튜닝판, MLX 6bit 스트리밍).

M4 에서 첫 소리 약 200ms, 실시간의 1.8배로 만든다 — 원격 GPU 의 콜드 스타트와 왕복 지연이 없다.
`asr_server.py` 와 같은 venv(`venv-voice`: mlx-audio·aiohttp)에서 파일 경로로 실행하고, 받아쓰기와
GPU 를 번갈아 쓸 수 있게 프로세스는 따로 둔다. 봇의 `speech.synthesize` 가 부르는
`/v1/audio/speech`(24kHz 모노 16bit PCM 스트리밍)만 받는다.

양자화 모델 만들기: `python -m mlx_audio.convert --hf-path 2R4mi/qwen3-tts-debi
--mlx-path models/qwen3-tts-debi-6bit -q --q-bits 6 --model-domain tts`(marlene 도 같다).
"""

import asyncio
import logging
import os
import threading

import mlx.core as mx
import numpy as np
from aiohttp import web
from mlx_audio.tts.utils import load_model

MODEL_DIR = os.getenv("VOICE_TTS_MODEL_DIR", os.path.expanduser("~/debimarlene/models"))
VOICES = ("debi", "marlene")
HOST = os.getenv("VOICE_TTS_HOST", "127.0.0.1")
PORT = int(os.getenv("VOICE_TTS_PORT", "18091"))
# 0.32초(코덱 4프레임)마다 조각을 낸다 — 더 줄이면 조각마다 붙는 비용이 실시간 여유를 갉아먹는다.
STREAMING_INTERVAL = 0.32

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("tts")


def load_voice(voice: str):
    m = load_model(os.path.join(MODEL_DIR, f"qwen3-tts-{voice}-6bit"))
    # mlx-audio 는 글자 임베딩(bf16 622MB)을 양자화에서 빼 둔다. 6bit 로 줄여도 받아쓰기로 되돌린
    # 발음이 그대로라 모델당 0.37GB 를 아낀다.
    m.talker.model.text_embedding = m.talker.model.text_embedding.to_quantized(group_size=64, bits=6)
    return m


models = {v: load_voice(v) for v in VOICES}
# 두 목소리의 코덱(speech tokenizer)은 바이트까지 같아 하나만 남긴다. 디코더 스트리밍 상태는 생성을
# 시작할 때마다 초기화되고 요청은 lock 으로 하나씩이라 섞이지 않는다. 인코더는 참조 음성 복제에만
# 쓰여 custom_voice 생성에는 필요 없다.
codec = models[VOICES[0]].speech_tokenizer
codec.encoder_model = None
for v in VOICES[1:]:
    models[v].speech_tokenizer = codec
mx.clear_cache()
# MLX 모델은 동시 호출에 안전하지 않고, 한 턴의 대사는 어차피 차례로 재생된다.
lock = asyncio.Lock()


def generate(voice: str, text: str, language: str, emit, stop: threading.Event) -> None:
    for r in models[voice].generate_custom_voice(text=text, speaker=voice, language=language,
                                                 stream=True, streaming_interval=STREAMING_INTERVAL):
        if stop.is_set():
            return
        emit((np.clip(np.array(r.audio), -1.0, 1.0) * 32767).astype(np.int16).tobytes())


async def handle_speech(request: web.Request) -> web.StreamResponse:
    body = await request.json()
    voice, text = body.get("voice"), str(body.get("input", "")).strip()
    if voice not in models or not text:
        return web.json_response({"error": "voice 나 input 이 잘못됐다"}, status=400)
    language = body.get("language", "Korean")

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    stop = threading.Event()
    resp = web.StreamResponse(headers={"Content-Type": "audio/pcm"})
    await resp.prepare(request)

    def produce() -> None:
        try:
            generate(voice, text, language, lambda pcm: loop.call_soon_threadsafe(queue.put_nowait, pcm), stop)
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, None)

    async with lock:
        worker = asyncio.create_task(asyncio.to_thread(produce))
        try:
            while (pcm := await queue.get()) is not None:
                await resp.write(pcm)
        except (ConnectionResetError, asyncio.CancelledError):
            # 끼어들기로 봇이 연결을 끊으면 남은 합성을 멈춰 다음 대답이 기다리지 않게 한다.
            stop.set()
            raise
        finally:
            await worker
    await resp.write_eof()
    return resp


async def handle_health(_: web.Request) -> web.Response:
    return web.json_response({"voices": list(models)})


def main() -> None:
    for voice in VOICES:
        generate(voice, "응.", "Korean", lambda _: None, threading.Event())
    log.info("ready %s on %s:%d", ",".join(VOICES), HOST, PORT)
    app = web.Application()
    app.add_routes([web.post("/v1/audio/speech", handle_speech), web.get("/health", handle_health)])
    web.run_app(app, host=HOST, port=PORT, print=None)


if __name__ == "__main__":
    main()
