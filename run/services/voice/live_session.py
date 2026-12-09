"""길드 하나의 실시간 음성 대화.

받아쓰기 → 앞단 LLM 스트리밍 → 화자별 TTS 를 이어 재생하고, 조회가 필요한 질문은 백엔드에 넘긴 뒤
결과가 오면 앞단이 다시 말로 전한다. 말하는 것은 언제나 앞단 하나다.
"""

import asyncio
import logging
import re
import time
from collections import deque
from typing import Any, Optional

import aiohttp

from run.services.voice_manager import VoiceManager
from run.utils.usage_metrics import record_async

from . import audio, backend, llm, speech
from .prompt import FRONT_SYSTEM
from .segmenter import Delegate, Pass, Segmenter, Speak

logger = logging.getLogger(__name__)

HISTORY_MESSAGES = 16
BARGE_IN_SEC = 0.5          # 봇이 말하는 중 유저가 이만큼 이어 말하면 멈춘다
MIN_TRANSCRIPT_CHARS = 2    # 이보다 짧은 받아쓰기(잡음·추임새)는 대화로 치지 않는다
DELEGATE_WAIT_SEC = 10      # 위임 결과를 전하기 전 앞단 말이 끝나기를 기다리는 한도

_DELEGATE_BLOCK_RE = re.compile(r"<위임>.*?(</위임>|$)", re.S)


def _ms_since(t0: float) -> int:
    return round((time.perf_counter() - t0) * 1000)


def _debug_dump(wav16k: bytes) -> None:
    import os
    d = os.getenv("VOICE_DEBUG_DIR")
    if d:
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, f"{time.strftime('%H%M%S')}.wav"), "wb") as f:
            f.write(wav16k)


class _TurnPlayer:
    """한 턴의 말 조각을 순서대로 합성해 하나의 스트리밍 소스로 이어 튼다."""

    def __init__(self, session: "LiveSession", t0: float):
        self._session = session
        self._t0 = t0
        self._queue: asyncio.Queue = asyncio.Queue()
        self._source: Optional[audio.StreamingPCMSource] = None
        self.first_audio_ms: Optional[int] = None
        self._worker = asyncio.create_task(self._run())

    def say(self, speaker: str, text: str) -> None:
        self._queue.put_nowait((speaker, text))

    async def finish(self) -> None:
        self._queue.put_nowait(None)
        await self._worker

    def cancel(self) -> None:
        self._worker.cancel()
        if self._source:
            self._source.close()

    async def _run(self) -> None:
        try:
            while (item := await self._queue.get()) is not None:
                speaker, text = item
                upsample = audio.Upsampler()
                try:
                    async for pcm in speech.synthesize(self._session.http, speaker, text):
                        if self._source is None:
                            self._source = audio.StreamingPCMSource()
                            if not self._session.start_playback(self._source):
                                return
                            self.first_audio_ms = _ms_since(self._t0)
                        self._source.feed(upsample(pcm))
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    logger.warning("[실시간] TTS 실패 (%s): %s", speaker, e)
        finally:
            if self._source:
                self._source.close()


class LiveSession:
    def __init__(self, guild_id: str, text_channel: Any):
        self.guild_id = guild_id
        self.text_channel = text_channel
        self.http = aiohttp.ClientSession()
        self.history: deque = deque(maxlen=HISTORY_MESSAGES)
        self.revision = 0
        self._utterance_seq = 0
        self._accepted_seq = 0
        self._utterances = set()
        self._turn: Optional[asyncio.Task] = None
        self._warm = asyncio.create_task(speech.warm(self.http))

    async def wait_warm(self, timeout: float = 20) -> None:
        """「말 걸면 돼」는 모델을 다 올린 뒤에 보낸다 — 먼저 보내면 첫 말이 6초 로딩에 묻힌다."""
        await asyncio.wait({self._warm}, timeout=timeout)

    async def close(self) -> None:
        self._warm.cancel()
        self._cancel_turn()
        pending = list(self._utterances)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        await self.http.close()

    @property
    def _voice_client(self):
        return VoiceManager().get_voice_client(self.guild_id)

    def is_speaking(self) -> bool:
        vc = self._voice_client
        return bool(vc and vc.is_playing())

    def start_playback(self, source: audio.StreamingPCMSource) -> bool:
        vc = self._voice_client
        if not vc or not vc.is_connected():
            return False
        if vc.is_playing():
            vc.stop()
        vc.play(source)
        return True

    def barge_in(self) -> None:
        """유저가 봇 말 위로 말하기 시작하면 바로 멈춘다. 백엔드 조회는 계속 돈다(결과는 맥락으로 남는다)."""
        self.revision += 1
        self._cancel_turn()
        vc = self._voice_client
        if vc and vc.is_playing():
            vc.stop()

    def on_utterance(self, member: Any, wav48: bytes) -> None:
        self._utterance_seq += 1
        task = asyncio.create_task(self._handle_utterance(member, wav48, time.perf_counter(), self._utterance_seq))
        self._utterances.add(task)
        task.add_done_callback(self._utterances.discard)

    def _cancel_turn(self) -> None:
        if self._turn and not self._turn.done() and self._turn is not asyncio.current_task():
            self._turn.cancel()

    async def _handle_utterance(self, member: Any, wav48: bytes, t0: float, seq: int) -> None:
        wav16k = await asyncio.to_thread(audio.discord_wav_to_16k_mono, wav48)
        await asyncio.to_thread(_debug_dump, wav16k)
        try:
            text = await speech.transcribe(self.http, wav16k)
        except Exception as e:
            logger.warning("[실시간] 받아쓰기 실패: %s", e)
            await record_async("voice", "asr_failure", asr=_ms_since(t0))
            return
        asr_ms = _ms_since(t0)
        if seq < self._accepted_seq:
            return
        if len(text.replace(" ", "")) < MIN_TRANSCRIPT_CHARS:
            logger.info("[실시간] 너무 짧은 발화 (%.1f초)", (len(wav16k) - 44) / 32000)
            return
        # 의미 있는 말이 들어왔을 때만 앞 턴을 끊는다 — 잡음 하나로 대답이 잘리지 않게.
        self._accepted_seq = seq
        self.revision += 1
        rev = self.revision
        self._cancel_turn()
        self._turn = asyncio.current_task()
        name = getattr(member, "display_name", None) or "누군가"
        self.history.append({"role": "user", "content": f"[{name}]: {text}"})
        await self._speak_turn(rev, t0, member, heard=f"{name}: {text}", asr_ms=asr_ms)

    async def _speak_turn(
        self,
        rev: int,
        t0: float,
        member: Any,
        heard: Optional[str] = None,
        asr_ms: Optional[int] = None,
        allow_delegate: bool = True,
    ) -> None:
        messages = [{"role": "system", "content": FRONT_SYSTEM}, *self.history]
        segmenter = Segmenter()
        player = _TurnPlayer(self, t0)
        parts: list[str] = []
        first_text_ms = None
        passed = False

        def dispatch(events) -> None:
            nonlocal passed
            for ev in events:
                if isinstance(ev, Speak):
                    player.say(ev.speaker, ev.text)
                elif isinstance(ev, Delegate) and allow_delegate:
                    asyncio.create_task(self._delegate(ev.task, rev, member))
                elif isinstance(ev, Pass):
                    passed = True

        try:
            async for delta in llm.stream_front(self.http, messages):
                if first_text_ms is None:
                    first_text_ms = _ms_since(t0)
                parts.append(delta)
                dispatch(segmenter.feed(delta))
            dispatch(segmenter.finish())
            await player.finish()
        except asyncio.CancelledError:
            player.cancel()
            raise
        except Exception:
            player.cancel()
            logger.exception("[실시간] 대화 처리 실패")
        finally:
            reply = "".join(parts).strip()
            if reply:
                self.history.append({"role": "assistant", "content": reply})

        await record_async("voice", "success" if player.first_audio_ms is not None else "pass" if passed else "failure",
                           asr=asr_ms, first_text=first_text_ms, first_audio=player.first_audio_ms)
        logger.info("[실시간] 받아쓰기 %s · 첫 글자 %s · 첫 소리 %s ms",
                    asr_ms, first_text_ms, player.first_audio_ms)
        if reply and not passed:
            asyncio.create_task(self._post_transcript(heard, reply))

    async def _delegate(self, task: str, rev: int, member: Any) -> None:
        context = "\n".join(m["content"] for m in list(self.history)[-6:])
        try:
            result = await backend.run_delegation(
                self.http, task, context,
                guild_id=self.guild_id,
                user_id=getattr(member, "id", None),
                channel=self.text_channel,
            )
        except Exception as e:
            logger.warning("[실시간] 위임 실패 (%s): %s", task, e)
            result = "조회에 실패함."
        self.history.append({"role": "user", "content": f"[조회 결과] {task}: {result}"})

        # 그 사이 새 말이 들어왔으면 결과는 맥락으로만 남기고, 앞단이 받아친 말이 끝난 뒤에 전한다.
        deadline = time.perf_counter() + DELEGATE_WAIT_SEC
        while rev == self.revision and time.perf_counter() < deadline:
            if not self.is_speaking() and (self._turn is None or self._turn.done()):
                break
            await asyncio.sleep(0.1)
        if rev != self.revision:
            return
        self._turn = asyncio.current_task()
        await self._speak_turn(rev, time.perf_counter(), member, allow_delegate=False)

    async def _post_transcript(self, heard: Optional[str], reply: str) -> None:
        spoken = _DELEGATE_BLOCK_RE.sub("", reply)
        spoken = re.sub(r"\[(데비|마를렌|둘다)\]\s*", lambda m: f"\n{m.group(1)}: ", spoken)
        spoken = re.sub(r"\n\s*\n", "\n", spoken).strip()
        msg = f"**{heard}**\n{spoken}" if heard else spoken
        try:
            await self.text_channel.send(msg[:1900])
        except Exception as e:
            logger.warning("[실시간] 텍스트 채널 전송 실패: %s", e)
