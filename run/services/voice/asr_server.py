"""미니에서 따로 도는 받아쓰기 서버(Qwen3-ASR, MLX).

봇과 같은 기계라 GPU 서버까지 오가는 시간이 없고, M4 에서 2.5초 발화가 0.3초 안팎에 끝난다.
봇 venv 와 섞지 않으려고 별도 venv(`venv-voice`: mlx-audio·aiohttp)에서 파일 경로로 실행한다 —
모듈로 띄우면 `run` 패키지가 봇 의존성을 끌어온다. 봇의 `speech.transcribe` 가 부르는
OpenAI 형식 `/v1/audio/transcriptions` 만 받는다.
"""

import asyncio
import io
import logging
import os
import wave

import numpy as np
from aiohttp import web
from mlx_audio.stt.utils import load_model

MODEL = os.getenv("VOICE_ASR_MODEL", "mlx-community/Qwen3-ASR-0.6B-8bit")
HOST = os.getenv("VOICE_ASR_HOST", "127.0.0.1")
PORT = int(os.getenv("VOICE_ASR_PORT", "18093"))
LANGUAGES = {"ko": "Korean", "en": "English", "ja": "Japanese", "zh": "Chinese"}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("asr")

model = load_model(MODEL)
# MLX 모델은 동시 호출에 안전하지 않다 — 발화가 겹쳐도 한 번에 하나씩 받아쓴다.
lock = asyncio.Lock()


def to_float32(wav_bytes: bytes) -> np.ndarray:
    with wave.open(io.BytesIO(wav_bytes)) as w:
        if w.getframerate() != 16000 or w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise ValueError("16kHz 모노 16bit WAV 만 받는다")
        pcm = w.readframes(w.getnframes())
    return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0


def transcribe(audio: np.ndarray, language: str, hotwords: list[str]) -> str:
    return model.generate(audio, language=language, hotwords=hotwords or None).text.strip()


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
        text = await asyncio.to_thread(transcribe, audio, language, hotwords)
    return web.json_response({"text": text})


async def handle_health(_: web.Request) -> web.Response:
    return web.json_response({"model": MODEL})


def main() -> None:
    transcribe(np.zeros(16000, dtype=np.float32), "Korean", [])
    log.info("ready %s on %s:%d", MODEL, HOST, PORT)
    app = web.Application(client_max_size=20 * 1024 * 1024)
    app.add_routes([web.post("/v1/audio/transcriptions", handle_transcribe), web.get("/health", handle_health)])
    web.run_app(app, host=HOST, port=PORT, print=None)


if __name__ == "__main__":
    main()
