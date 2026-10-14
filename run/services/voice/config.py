"""실시간 음성 대화 설정. 주소·키 위치는 공개 레포에 두지 않고 secrets/bot.env 에서 읽는다."""

import os
from functools import lru_cache

DEFAULT_LLM_BASE = "https://apis.opengateway.ai/v1"
DEFAULT_FRONT_MODELS = "deepseek/deepseek-v4.1-flash-ultrafast,z-ai/glm-5.3-flash-ultrafast"
DEFAULT_BACKEND_MODEL = "deepseek/deepseek-v4.1-flash-ultrafast"


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def asr_url() -> str:
    return _env("VOICE_ASR_URL").rstrip("/")


def tts_url(speaker: str) -> str:
    return _env(f"VOICE_TTS_{speaker.upper()}_URL").rstrip("/")


def llm_base() -> str:
    return _env("VOICE_LLM_BASE", DEFAULT_LLM_BASE).rstrip("/")


def front_models() -> list[str]:
    return [m.strip() for m in _env("VOICE_FRONT_MODELS", DEFAULT_FRONT_MODELS).split(",") if m.strip()]


def backend_model() -> str:
    return _env("VOICE_BACKEND_MODEL", DEFAULT_BACKEND_MODEL)


def hedge_seconds() -> float:
    """첫 모델이 이 시간 안에 첫 글자를 못 내면 다음 모델을 동시에 띄운다(게이트웨이 꼬리 지연 대비)."""
    return int(_env("VOICE_HEDGE_MS", "700")) / 1000


@lru_cache(maxsize=1)
def llm_key() -> str:
    path = _env("VOICE_LLM_KEY_FILE")
    if not path:
        return ""
    with open(os.path.expanduser(path), encoding="utf-8") as f:
        return f.read().strip()


def is_configured() -> bool:
    return bool(asr_url() and tts_url("debi") and tts_url("marlene") and _env("VOICE_LLM_KEY_FILE"))


def is_live_user(user_id: int) -> bool:
    """실시간 모드는 아직 시험 중이라 허용된 사람이 /듣기 를 켰을 때만 쓴다."""
    from run.core import config as bot_config

    allowed = {u.strip() for u in _env("VOICE_LIVE_USERS").split(",") if u.strip()}
    if bot_config.OWNER_ID:
        allowed.add(str(bot_config.OWNER_ID).strip())
    return str(user_id) in allowed
