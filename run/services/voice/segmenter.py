"""앞단 LLM 이 흘리는 글을 화자별 말 조각·위임·패스로 자른다.

첫 조각은 첫 구절에서 바로 끊어 TTS 를 일찍 출발시키고, 그 뒤는 문장 단위로 보내 억양을 살린다.
"""

import re
from dataclasses import dataclass
from typing import Union

TAG_RE = re.compile(r"\[(데비|마를렌|둘다|패스)\]")
DELEGATE_OPEN = "<위임>"
DELEGATE_CLOSE = "</위임>"
FIRST_CUT = re.compile(r"[,.!?~…\n]+")
SENTENCE_CUT = re.compile(r"[.!?~…\n]+")
_SPEAKERS = {"데비": "debi", "마를렌": "marlene", "둘다": "debi"}

_STAGE_RE = re.compile(r"\*[^*]*\*|\([^)]*\)|（[^）]*）")
_NAME_PREFIX_RE = re.compile(r"(?:^|\s)(?:데비|마를렌)\s*:\s*")
_LAUGH_RE = re.compile(r"[ㅋㅎㅠㅜ]{2,}")
_NON_BMP_RE = re.compile(r"[\U00010000-\U0010ffff]")


@dataclass
class Speak:
    speaker: str
    text: str


@dataclass
class Delegate:
    task: str


@dataclass
class Pass:
    pass


Event = Union[Speak, Delegate, Pass]


def clean_for_speech(text: str) -> str:
    text = _STAGE_RE.sub(" ", text)
    text = _NAME_PREFIX_RE.sub(" ", text)
    text = _LAUGH_RE.sub(" ", text)
    text = _NON_BMP_RE.sub("", text)
    return re.sub(r"\s+", " ", text).strip()


class Segmenter:
    def __init__(self):
        self._buf = ""
        self._speaker = None
        self._pending = ""
        self._sent_in_segment = 0

    def feed(self, delta: str) -> list[Event]:
        self._buf += delta
        return self._drain(final=False)

    def finish(self) -> list[Event]:
        events = self._drain(final=True)
        self._flush_segment(events)
        return events

    def _drain(self, final: bool) -> list[Event]:
        events: list[Event] = []
        while self._buf:
            tag = TAG_RE.search(self._buf)
            open_at = self._buf.find(DELEGATE_OPEN)
            marks = [i for i in (tag.start() if tag else -1, open_at) if i >= 0]
            if not marks:
                keep = 0 if final else self._partial_mark_len(self._buf)
                self._add_text(self._buf[: len(self._buf) - keep], events)
                self._buf = self._buf[len(self._buf) - keep:]
                break
            first = min(marks)
            self._add_text(self._buf[:first], events)
            self._buf = self._buf[first:]
            if self._buf.startswith(DELEGATE_OPEN):
                close_at = self._buf.find(DELEGATE_CLOSE)
                if close_at < 0 and not final:
                    break
                body = self._buf[len(DELEGATE_OPEN): close_at if close_at >= 0 else len(self._buf)]
                self._buf = self._buf[close_at + len(DELEGATE_CLOSE):] if close_at >= 0 else ""
                if body.strip():
                    events.append(Delegate(body.strip()))
                continue
            m = TAG_RE.match(self._buf)
            self._flush_segment(events)
            if m.group(1) == "패스":
                self._speaker = "pass"
                events.append(Pass())
            else:
                self._speaker = _SPEAKERS[m.group(1)]
            self._buf = self._buf[m.end():]
        return events

    @staticmethod
    def _partial_mark_len(buf: str) -> int:
        """끝에 반쯤 온 [태그 나 <위임> 은 다음 조각과 합쳐 보도록 남긴다."""
        for opener in ("[", "<"):
            i = buf.rfind(opener)
            if i >= 0 and len(buf) - i <= 6 and ("]" if opener == "[" else ">") not in buf[i:]:
                return len(buf) - i
        return 0

    def _add_text(self, text: str, events: list[Event]) -> None:
        if not text:
            return
        if self._speaker is None:
            self._speaker = "debi"
        if self._speaker == "pass":
            return
        self._pending += text
        while True:
            pattern = FIRST_CUT if self._sent_in_segment == 0 else SENTENCE_CUT
            cut = None
            for m in pattern.finditer(self._pending):
                if len(clean_for_speech(self._pending[: m.end()])) >= 4:
                    cut = m.end()
                    break
            if cut is None:
                return
            chunk = clean_for_speech(self._pending[:cut])
            self._pending = self._pending[cut:]
            if chunk:
                events.append(Speak(self._speaker, chunk))
                self._sent_in_segment += 1

    def _flush_segment(self, events: list[Event]) -> None:
        if self._speaker not in (None, "pass"):
            chunk = clean_for_speech(self._pending)
            if chunk:
                events.append(Speak(self._speaker, chunk))
        self._pending = ""
        self._sent_in_segment = 0
