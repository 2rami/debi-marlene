"""디스코드 PCM(48kHz 스테레오) ↔ 모델 PCM(받아쓰기 16kHz·TTS 24kHz 모노) 변환과 스트리밍 재생 소스."""

import io
import threading
import wave

import discord
import numpy as np

FRAME_BYTES = 3840  # 디스코드가 20ms 마다 가져가는 48kHz 스테레오 16bit 한 프레임
_SILENCE = b"\x00" * FRAME_BYTES


def discord_wav_to_16k_mono(wav48: bytes) -> bytes:
    with wave.open(io.BytesIO(wav48), "rb") as r:
        pcm = r.readframes(r.getnframes())
    samples = np.frombuffer(pcm, dtype=np.int16)
    samples = samples[: len(samples) // 6 * 6].astype(np.float32)
    mono16 = samples.reshape(-1, 2).mean(axis=1).reshape(-1, 3).mean(axis=1)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(mono16.astype(np.int16).tobytes())
    return buf.getvalue()


class Upsampler:
    """24kHz 모노 → 48kHz 스테레오. 조각 사이에서 직전 샘플을 이어받아 경계가 튀지 않게 선형 보간한다."""

    def __init__(self):
        self._last = 0.0

    def __call__(self, pcm24: bytes) -> bytes:
        x = np.frombuffer(pcm24, dtype=np.int16).astype(np.float32)
        if not len(x):
            return b""
        prev = np.concatenate(([self._last], x[:-1]))
        up = np.empty(len(x) * 2, dtype=np.float32)
        up[0::2] = (prev + x) / 2
        up[1::2] = x
        self._last = float(x[-1])
        return np.repeat(up.astype(np.int16), 2).tobytes()


class StreamingPCMSource(discord.AudioSource):
    """TTS 가 흘려주는 대로 재생한다. 아직 안 온 구간은 무음으로 메우고, close() 뒤 다 비우면 끝난다."""

    def __init__(self):
        self._buf = bytearray()
        self._lock = threading.Lock()
        self._closed = False

    def feed(self, pcm48: bytes) -> None:
        with self._lock:
            self._buf.extend(pcm48)

    def close(self) -> None:
        with self._lock:
            self._closed = True

    def read(self) -> bytes:
        with self._lock:
            if len(self._buf) >= FRAME_BYTES:
                frame = bytes(self._buf[:FRAME_BYTES])
                del self._buf[:FRAME_BYTES]
                return frame
            if not self._closed:
                return _SILENCE
            if self._buf:
                frame = bytes(self._buf).ljust(FRAME_BYTES, b"\x00")
                self._buf.clear()
                return frame
            return b""

    def is_opus(self) -> bool:
        return False
