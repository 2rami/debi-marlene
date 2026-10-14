"""
미니에 상주하는 데비·마를렌 목소리 서버(run/services/voice/tts_server.py) 클라이언트.

실시간 음성 대화와 같은 서버를 쓴다 — 원격 GPU 처럼 잠들지 않아 첫 요청도 바로 나온다.
"""

import hashlib
import logging
import os
import wave
from typing import Optional

import aiohttp

from run.services.voice import config as voice_config
from run.services.voice import speech

logger = logging.getLogger(__name__)

SAMPLE_RATE = 24000
# 300자 읽기가 실시간의 절반 남짓 걸리고 실시간 대화와 차례를 나눠 쓰므로 넉넉히 둔다.
TIMEOUT_SEC = 120


class LocalTTSClient:

    def __init__(self):
        self.temp_dir = "/tmp/tts_audio"
        self._session: Optional[aiohttp.ClientSession] = None
        os.makedirs(self.temp_dir, exist_ok=True)

    async def initialize(self):
        if not (voice_config.tts_url("debi") and voice_config.tts_url("marlene")):
            raise RuntimeError("VOICE_TTS_DEBI_URL / VOICE_TTS_MARLENE_URL 이 설정되지 않음")

    async def text_to_speech(
        self,
        text: str,
        speaker: str = "debi",
        output_path: Optional[str] = None,
        **_,
    ) -> str:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        pcm = b"".join([chunk async for chunk in speech.synthesize(self._session, speaker, text, timeout=TIMEOUT_SEC)])
        if not pcm:
            raise RuntimeError("TTS 서버가 빈 소리를 돌려줌")

        if output_path is None:
            text_hash = hashlib.md5(f"{speaker}:{text}".encode()).hexdigest()[:12]
            output_path = os.path.join(self.temp_dir, f"local_{speaker}_{text_hash}.wav")
        with wave.open(output_path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SAMPLE_RATE)
            w.writeframes(pcm)
        return output_path

    def cleanup_temp_files(self):
        try:
            for file in os.listdir(self.temp_dir):
                if file.startswith("local_"):
                    os.remove(os.path.join(self.temp_dir, file))
        except Exception as e:
            logger.error(f"임시 파일 정리 실패: {e}")
