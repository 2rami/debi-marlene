"""챗 서비스 진입점.

CHAT_BACKEND 환경변수로 백엔드 선택:
    CHAT_BACKEND=deepseek → 딥시크(OpenGateway) + 도구 루프 (기본값)
    CHAT_BACKEND=managed  → Anthropic Managed Agents (Anthropic 서버가 loop)

Managed 사용 전 사전 작업:
    python3 scripts/setup_managed_agent.py   # 한 번만 실행해서 ID 발급
    # 출력된 MANAGED_ENV_ID, MANAGED_AGENT_ID를 .env에 저장
"""

import os

__all__ = ["get_chat_client"]


def get_chat_client():
    """CHAT_BACKEND 환경변수에 따라 적절한 클라이언트 인스턴스 반환.

    두 클라이언트 모두 동일한 `chat(message, history, context)` 인터페이스를 구현하고
    `build_chat_agent(client)`로 LangGraph에 주입된다.
    """
    backend = os.getenv("CHAT_BACKEND", "deepseek").lower()
    if backend == "managed":
        from .managed_agents_client import ManagedAgentsClient
        return ManagedAgentsClient()
    from .deepseek_chat_client import DeepSeekChatClient
    return DeepSeekChatClient()
