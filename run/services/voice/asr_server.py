"""미니에서 따로 도는 받아쓰기 서버(Qwen3-ASR, MLX).

봇과 같은 기계라 GPU 서버까지 오가는 시간이 없고, M4 에서 2.5초 발화가 0.3초 안팎에 끝난다.
봇 venv 와 섞지 않으려고 별도 venv(`venv-voice`: mlx-audio·aiohttp)에서 파일 경로로 실행한다 —
모듈로 띄우면 `run` 패키지가 봇 의존성을 끌어온다. 봇의 `speech.transcribe` 가 부르는
OpenAI 형식 `/v1/audio/transcriptions` 만 받는다.
"""

import asyncio
import gc
import io
import logging
import os
import re
import time
import wave

import mlx.core as mx
import numpy as np
from aiohttp import web
from mlx_audio.stt.utils import load_model

MODEL = os.getenv("VOICE_ASR_MODEL", "mlx-community/Qwen3-ASR-0.6B-8bit")
HOST = os.getenv("VOICE_ASR_HOST", "127.0.0.1")
PORT = int(os.getenv("VOICE_ASR_PORT", "18093"))
LANGUAGES = {"ko": "Korean", "en": "English", "ja": "Japanese", "zh": "Chinese"}
# 실시간 대화를 켠 동안만 쓰여 대부분의 시간 쉰다 — 쉬는 1.1GB 를 들고 있지 않고 부를 때 다시 올린다.
IDLE_UNLOAD_SEC = int(os.getenv("VOICE_ASR_IDLE_SEC", "600"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("asr")

model = None
last_used = 0.0
# MLX 모델은 동시 호출에 안전하지 않다 — 발화가 겹쳐도 한 번에 하나씩 받아쓴다. 올리고 내리는 것도 이 안에서.
lock = asyncio.Lock()


def load() -> None:
    global model
    model = load_model(MODEL)
    transcribe(np.zeros(16000, dtype=np.float32), "Korean", [])
    log.info("loaded %s", MODEL)


async def ensure_loaded() -> None:
    global last_used
    if model is None:
        await asyncio.to_thread(load)
    last_used = time.monotonic()


def to_float32(wav_bytes: bytes) -> np.ndarray:
    with wave.open(io.BytesIO(wav_bytes)) as w:
        if w.getframerate() != 16000 or w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise ValueError("16kHz 모노 16bit WAV 만 받는다")
        pcm = w.readframes(w.getnframes())
    return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0


def echoes_hotwords(text: str, hotwords: list[str]) -> bool:
    pieces = [p.strip(" .。") for p in re.split(r"[,，、]", text)]
    return sum(p in hotwords for p in pieces) >= 3


def transcribe(audio: np.ndarray, language: str, hotwords: list[str]) -> str:
    text = model.generate(audio, language=language, hotwords=hotwords or None).text.strip()
    # 말소리가 거의 없으면 받아쓸 말 대신 넘겨준 용어 목록을 그대로 읊는다(0.2초 「야」·잡음에서 재현).
    if hotwords and echoes_hotwords(text, hotwords):
        log.info("용어 목록을 읊어 용어 없이 다시 받아쓴다")
        text = model.generate(audio, language=language).text.strip()
    return text


async def handle_transcribe(request: web.Request) -> web.Response:
    form = await request.post()
    upload = form.get("file")
    if upload is None:
        return web.json_response({"error": "file 이 없다"}, status=400)
    try:
        audio = to_float32(upload.file.read())
    except Exception as e:
        return web.json_response({"error": str(e)}, status=400)
    language = LANGUAGES.get(str(form.get("language", "ko")), "Korean")
    hotwords = [w.strip() for w in str(form.get("prompt", "")).split(",") if w.strip()]
    async with lock:
        await ensure_loaded()
        text = await asyncio.to_thread(transcribe, audio, language, hotwords)
    return web.json_response({"text": text})


async def handle_warm(_: web.Request) -> web.Response:
    """실시간 대화를 켤 때 봇이 부른다 — 첫 발화가 모델 올리기를 기다리지 않게."""
    async with lock:
        await ensure_loaded()
    return web.json_response({"loaded": True})


async def handle_health(_: web.Request) -> web.Response:
    return web.json_response({"model": MODEL, "loaded": model is not None})


async def reaper(app: web.Application):
    async def sweep() -> None:
        global model
        while True:
            await asyncio.sleep(60)
            async with lock:
                if model is not None and time.monotonic() - last_used > IDLE_UNLOAD_SEC:
                    model = None
                    gc.collect()
                    mx.clear_cache()
                    log.info("unloaded (idle %ds)", IDLE_UNLOAD_SEC)

    task = asyncio.create_task(sweep())
    yield
    task.cancel()


def main() -> None:
    log.info("ready %s on %s:%d (모델은 첫 요청에 올린다)", MODEL, HOST, PORT)
    app = web.Application(client_max_size=20 * 1024 * 1024)
    app.cleanup_ctx.append(reaper)
    app.add_routes([web.post("/v1/audio/transcriptions", handle_transcribe), web.post("/warm", handle_warm),
                    web.get("/health", handle_health)])
    web.run_app(app, host=HOST, port=PORT, print=None)


if __name__ == "__main__":
    main()
