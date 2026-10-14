"""받아쓰기(Qwen3-ASR)와 캐릭터 목소리 합성(Qwen3-TTS 파인튜닝판) 서버 호출."""

import asyncio
from typing import AsyncIterator

import aiohttp

from . import config

# 고유명사가 받아쓰기 오류의 대부분이라 미리 알려 둔다.
ASR_CONTEXT = (
    "데비, 데비야, 마를렌, 마를렌아, 뎁마, 이터널 리턴, 루미아 섬, 실험체, 랭겜, 랭크, 패치, 너프, 버프, "
    "전적, MMR, 티어, 다이아, 미스릴, 이터니티, 시즌, 동접"
)
TTS_VOICE = {"debi": "debi", "marlene": "marlene"}


async def transcribe(http: aiohttp.ClientSession, wav16k: bytes) -> str:
    # 언어 자동 판별에 맡기면 짧거나 작은 소리를 중국어 추임새(「嗯。」)로 받아쓴다 — 한국어로 고정한다.
    form = aiohttp.FormData()
    form.add_field("model", "qwen3-asr")
    form.add_field("language", "ko")
    form.add_field("prompt", ASR_CONTEXT)
    form.add_field("file", wav16k, filename="speech.wav", content_type="audio/wav")
    async with http.post(f"{config.asr_url()}/v1/audio/transcriptions", data=form,
                         timeout=aiohttp.ClientTimeout(total=10)) as r:
        if r.status != 200:
            raise RuntimeError(f"ASR {r.status} {(await r.text())[:200]}")
        return ((await r.json()).get("text") or "").strip()


async def warm(http: aiohttp.ClientSession) -> None:
    """두 서버는 쉬면 모델을 내린다 — 실시간 대화를 켤 때 미리 올려 첫 턴이 로딩(최대 9초)을 기다리지 않게."""
    async def post(url: str) -> None:
        async with http.post(url, timeout=aiohttp.ClientTimeout(total=60)) as r:
            await r.read()

    urls = {f"{config.asr_url()}/warm"} | {f"{config.tts_url(s)}/warm" for s in TTS_VOICE}
    await asyncio.gather(*(post(u) for u in urls), return_exceptions=True)


async def synthesize(http: aiohttp.ClientSession, speaker: str, text: str,
                     timeout: float = 30) -> AsyncIterator[bytes]:
    """24kHz 모노 16bit PCM 을 도착하는 대로 낸다(샘플 경계에 맞춰 짝수 바이트로)."""
    body = {"input": text, "voice": TTS_VOICE[speaker], "language": "Korean"}
    async with http.post(f"{config.tts_url(speaker)}/v1/audio/speech", json=body,
                         timeout=aiohttp.ClientTimeout(total=timeout)) as r:
        if r.status != 200:
            raise RuntimeError(f"TTS {speaker} {r.status} {(await r.text())[:200]}")
        carry = b""
        async for chunk in r.content.iter_any():
            data = carry + chunk
            even = len(data) // 2 * 2
            carry = data[even:]
            if even:
                yield data[:even]

