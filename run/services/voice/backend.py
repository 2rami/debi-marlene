"""앞단이 넘긴 조회를 도구로 처리하는 백엔드. 앞단이 말을 이어 가는 동안 뒤에서 돈다(GPT-Live 의 delegation 자리)."""

from typing import Any

import aiohttp

from run.services.chat.agent_tools import openai_tools, run_tool_loop

from . import config, llm

MAX_TOOL_ROUNDS = 3

BACKEND_SYSTEM = """너는 디스코드 봇의 조회 담당이다. 요청을 도구로 확인하고 사실만 2~3문장으로 요약해 돌려준다.
캐릭터 말투·인사·추측 없이 사실만 쓴다. 도구로 못 찾았으면 못 찾았다고만 쓴다.
요청에 닉네임이 없어서 전적을 조회할 수 없으면 닉네임이 필요하다고만 쓴다."""

TOOLS = openai_tools("search_patchnote", "search_player_stats", "get_character_stats",
                     "get_season_info", "get_online_players", "recall_about_user")


async def run_delegation(
    http: aiohttp.ClientSession,
    task: str,
    context: str,
    *,
    guild_id: Any,
    user_id: Any,
    channel: Any,
) -> str:
    messages = [
        {"role": "system", "content": BACKEND_SYSTEM},
        {"role": "user", "content": f"최근 대화:\n{context}\n\n조회 요청: {task}"},
    ]
    result = await run_tool_loop(
        lambda msgs, tools: llm.complete(http, config.backend_model(), msgs, tools=tools,
                                         tool_choice="auto", max_tokens=600, temperature=0.2),
        messages, TOOLS, max_rounds=MAX_TOOL_ROUNDS, guild_id=guild_id, user_id=user_id, channel=channel,
    )
    if result is None:
        return "조회가 길어져 결론을 못 냈음."
    return result or "조회 결과가 비어 있음."
