"""텍스트 채팅 에이전트와 음성 대화 백엔드가 같이 쓰는 도구 실행부."""

import asyncio
import json
import logging
from typing import Any, Awaitable, Callable, Optional

logger = logging.getLogger(__name__)


def _spec(name: str, description: str, properties: Optional[dict] = None, required: Optional[list] = None) -> dict:
    return {"type": "function", "function": {
        "name": name,
        "description": description,
        "parameters": {"type": "object", "properties": properties or {}, "required": required or []},
    }}


# OpenAI 형식 도구 정의. 실행은 아래 execute_tool 이 맡는다.
TOOL_SPECS = {s["function"]["name"]: s for s in [
    _spec("search_patchnote",
          "이터널 리턴 최신 패치노트에서 캐릭터나 키워드 관련 변경사항을 검색한다. "
          "패치·너프·버프·밸런스·조정·상향·하향, 캐릭터의 바뀐 점을 물을 때 쓴다.",
          {"query": {"type": "string", "description": "캐릭터 이름이나 검색 키워드가 든 원본 메시지"}}, ["query"]),
    _spec("search_player_stats",
          "플레이어의 현재 시즌 전적·MMR·티어·승률을 조회한다. 결과 카드는 채널에 자동으로 올라간다.",
          {"nickname": {"type": "string", "description": "이터널 리턴 게임 닉네임"}}, ["nickname"]),
    _spec("get_character_stats",
          "최근 기간 다이아+ 티어 캐릭터 승률·픽률 상위를 조회한다(요즘 센 캐릭, 티어, 픽률). 결과 화면은 채널에 자동으로 올라간다.",
          {"period": {"type": "integer", "description": "최근 며칠(1/3/7, 기본 7)"}}),
    _spec("get_season_info", "현재 시즌 이름과 진행 일차를 조회한다."),
    _spec("get_online_players", "지금 스팀 동시 접속자 수를 조회한다."),
    _spec("remember_about_user",
          "유저가 명시적으로 알려준 사실(닉네임·메인 캐릭·호칭·봇 캐릭터 정정)을 영구 저장한다. "
          "농담·감정 표현·추측은 저장하지 않는다.",
          {"fact": {"type": "string", "description": "한 줄 요약. 예: '유저 닉네임은 모모'"}}, ["fact"]),
    _spec("recall_about_user", "이 유저에 대해 저장해 둔 사실을 불러온다."),
    _spec("forget_about_user", "저장해 둔 사실 하나를 지운다. 유저가 잊어 달라고 할 때만 쓴다.",
          {"fact": {"type": "string", "description": "지울 사실. recall_about_user 로 정확한 글을 먼저 확인한다"}}, ["fact"]),
    _spec("reset_my_memory", "이 유저에 대해 저장한 기억을 전부 지운다. 유저가 처음부터 다시 하자고 분명히 말할 때만 쓴다."),
]}


def openai_tools(*names: str) -> list[dict]:
    return [TOOL_SPECS[n] for n in names]


async def run_tool_loop(
    complete: Callable[[list[dict], list[dict]], Awaitable[dict]],
    messages: list[dict],
    tools: list[dict],
    *,
    max_rounds: int,
    guild_id: Optional[Any] = None,
    user_id: Optional[Any] = None,
    channel: Optional[Any] = None,
    trace: Optional[list] = None,
) -> Optional[str]:
    """모델이 도구를 그만 부를 때까지 돌려 마지막 답을 낸다. 라운드를 다 쓰면 None. messages 에 대화가 덧붙는다."""
    for _ in range(max_rounds):
        msg = await complete(messages, tools)
        calls = msg.get("tool_calls") or []
        if not calls:
            return (msg.get("content") or "").strip()
        messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        for call in calls:
            fn = call.get("function", {})
            name = fn.get("name", "")
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            result = str(await execute_tool(name, args, guild_id=guild_id, user_id=user_id, channel=channel))
            logger.info("도구 %s(%s) → %s", name, args, result[:80])
            if trace is not None:
                trace.append({"type": "tool_call", "tool": name, "input": args, "result_preview": result[:200]})
            messages.append({"role": "tool", "tool_call_id": call.get("id"), "content": result[:3000]})
    return None


async def execute_tool(
    name: str,
    tool_input: dict,
    *,
    guild_id: Optional[Any] = None,
    user_id: Optional[Any] = None,
    channel: Optional[Any] = None,
) -> str:
    """에이전트 도구 하나를 실행해 모델에게 돌려줄 글을 만든다. channel 이 있으면 결과 화면도 그 채널에 보낸다."""
    try:
        if name == "search_patchnote":
            from .patchnote_search import get_patch_context
            query = tool_input.get("query", "")
            context, _info = await get_patch_context(query)
            return context or "관련 패치노트 항목을 찾지 못함."

        if name == "remember_about_user":
            fact = (tool_input.get("fact") or "").strip()
            if not fact:
                return "저장할 내용이 비어있어."
            from .chat_memory import add_correction
            add_correction(
                fact,
                guild_id=guild_id,
                user_id=user_id,
            )
            return f"OK 기억함: {fact[:80]}"

        if name == "recall_about_user":
            from .chat_memory import get_corrections_prompt
            prompt_text = get_corrections_prompt(
                guild_id,
                user_id,
            )
            if not prompt_text.strip():
                return "저장된 정보 없음. 유저가 알려준 게 아직 없어."
            return prompt_text.strip()

        if name == "forget_about_user":
            fact = (tool_input.get("fact") or "").strip()
            if not fact:
                return "삭제할 내용을 명시해."
            from run.services.memory.db import connect
            from .chat_memory import _scope
            g, u = _scope(guild_id, user_id)
            with connect() as conn:
                cur = conn.execute(
                    "DELETE FROM corrections WHERE guild_id=? AND user_id=? AND text=?",
                    (g, u, fact),
                )
                deleted = cur.rowcount
            return f"OK 잊었어 ({deleted}개 삭제)" if deleted else "그런 내용 저장된 적 없음"

        if name == "get_conversation_stats":
            import time
            from run.services.memory import session_store
            sess = session_store.get_session(guild_id, user_id)
            if not sess:
                return "세션 정보 없음 (방금 시작)"
            last_active_min = int((time.time() - sess["last_active"]) / 60)
            return (
                f"턴 수: {sess['turn_count']} / "
                f"마지막 활동: {last_active_min}분 전 / "
                f"session_id: {sess['session_id']}"
            )

        if name == "reset_my_memory":
            from run.services.memory import session_store
            from .chat_memory import clear_corrections
            session_store.delete_session(guild_id, user_id)
            wiped = clear_corrections(guild_id, user_id)
            return (
                f"OK 전부 초기화했어 (세션 + 저장된 기억 {wiped}개). "
                "다음 메시지부터 너 관련 정보는 아무것도 몰라."
            )

        if name == "search_player_stats":
            from run.services.eternal_return.api_client import (
                get_player_basic_data,
                get_player_played_seasons,
            )
            nickname = tool_input.get("nickname", "")
            data, played_seasons = await asyncio.gather(
                get_player_basic_data(nickname),
                get_player_played_seasons(nickname),
                return_exceptions=True,
            )
            if isinstance(data, Exception) or not data:
                return f"'{nickname}' 플레이어를 찾을 수 없음."
            if isinstance(played_seasons, Exception):
                played_seasons = []

            channel = channel
            if channel is not None:
                try:
                    from run.views.stats_view import StatsLayoutView
                    view = StatsLayoutView(data, played_seasons)
                    await channel.send(view=view)
                    logger.info("StatsLayoutView 전송 완료: %s", nickname)
                except Exception as e:
                    logger.warning("StatsLayoutView 전송 실패: %s", e)

            return summarize_player_data(data)

        if name == "get_character_stats":
            from run.services.eternal_return.api_client import get_character_stats
            period = int(tool_input.get("period", 7) or 7)
            stats_data = await get_character_stats(dt=period, team_mode="SQUAD", tier="diamond_plus")
            if not stats_data:
                return "캐릭터 통계 데이터를 가져오지 못함."

            channel = channel
            if channel is not None:
                try:
                    from run.views.character_view import CharacterStatsView
                    view = CharacterStatsView(stats_data, period=period)
                    await channel.send(view=view)
                    logger.info("CharacterStatsView 전송 완료 (period=%d)", period)
                except Exception as e:
                    logger.warning("CharacterStatsView 전송 실패: %s", e)

            return summarize_character_stats(stats_data, period)

        if name == "get_season_info":
            from run.services.eternal_return.api_client import get_current_season_info
            info = get_current_season_info()
            season_name = info.get("name", "알 수 없음")
            day = info.get("day", 0)
            start_date = info.get("start_date")

            channel = channel
            if channel is not None:
                try:
                    import discord
                    desc_lines = [f"**{season_name}**"]
                    if day > 0:
                        desc_lines[0] += f" | {day}일차"
                    if start_date:
                        desc_lines.append(f"시작일: {start_date.strftime('%Y.%m.%d')}")
                    embed = discord.Embed(
                        title="이터널 리턴 시즌 정보",
                        description="\n".join(desc_lines),
                        color=0x4A90D9,
                    )
                    embed.set_thumbnail(
                        url="https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/1049590/fa56f360467f675b777dd18a6315f00c84a7b9c4/header.jpg"
                    )
                    await channel.send(embed=embed)
                except Exception as e:
                    logger.warning("시즌 Embed 전송 실패: %s", e)

            summary = f"현재 시즌: {season_name}"
            if day > 0:
                summary += f" ({day}일차)"
            return summary

        if name == "get_online_players":
            import aiohttp
            STEAM_URL = "https://api.steampowered.com/ISteamUserStats/GetNumberOfCurrentPlayers/v1/?appid=1049590"
            count = None
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(STEAM_URL, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                        if resp.status == 200:
                            d = await resp.json()
                            if d.get("response", {}).get("result") == 1:
                                count = d["response"]["player_count"]
            except Exception as e:
                logger.warning("Steam API 호출 실패: %s", e)

            if count is None:
                return "동접자 수를 가져오지 못함 (Steam API 오류)."

            channel = channel
            if channel is not None:
                try:
                    import discord
                    embed = discord.Embed(
                        title="이터널 리턴 동접자",
                        description=f"현재 **{count:,}**명이 플레이 중",
                        color=0x1B2838,
                    )
                    embed.set_thumbnail(
                        url="https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/1049590/fa56f360467f675b777dd18a6315f00c84a7b9c4/header.jpg"
                    )
                    embed.set_footer(text="Steam 기준")
                    await channel.send(embed=embed)
                except Exception as e:
                    logger.warning("동접 Embed 전송 실패: %s", e)

            return f"현재 동접자 {count:,}명 (Steam 기준)"

        return f"알 수 없는 도구: {name}"
    except Exception as e:
        logger.error("도구 %s 실행 실패: %s", name, e)
        return f"도구 실행 중 에러: {e}"

def summarize_player_data(data: dict) -> str:
    nickname = data.get("nickname", "?")
    stats = data.get("stats", {})
    mmr = stats.get("mmr") or data.get("mmr")
    tier = data.get("tier") or stats.get("tier")
    win_rate = stats.get("winRate") or stats.get("win_rate")
    top1 = stats.get("top1") or stats.get("first") or stats.get("wins")
    total_games = stats.get("total") or stats.get("totalGames") or stats.get("games")

    parts = [f"닉네임: {nickname}"]
    if mmr is not None:
        parts.append(f"MMR: {mmr}")
    if tier:
        parts.append(f"티어: {tier}")
    if win_rate is not None:
        parts.append(f"승률: {win_rate}%")
    if top1 is not None:
        parts.append(f"1등 횟수: {top1}")
    if total_games is not None:
        parts.append(f"총 게임: {total_games}")
    return " / ".join(parts)

def summarize_character_stats(stats_data: dict, period: int) -> str:
    from run.services.eternal_return.api_client import game_data
    raw = stats_data.get("characterStatSnapshot", {}).get("characterStats", []) or []
    total_games_all = sum(c.get("count", 0) for c in raw)

    processed = []
    for c in raw:
        char_id = c.get("key", 0)
        games = c.get("count", 0)
        weapons = c.get("weaponStats", []) or []
        if weapons:
            wins = sum(w.get("win", 0) for w in weapons)
            wgames = sum(w.get("count", 0) for w in weapons)
            win_rate = (wins / wgames * 100) if wgames else 0
            tier_score = weapons[0].get("tierScore", 0)
        else:
            win_rate, tier_score = 0, 0
        pick_rate = (games / total_games_all * 100) if total_games_all else 0
        processed.append({
            "name": game_data.get_character_name(char_id) or f"#{char_id}",
            "win_rate": win_rate,
            "pick_rate": pick_rate,
            "tier_score": tier_score,
            "games": games,
        })

    processed.sort(key=lambda x: x["tier_score"], reverse=True)
    top = processed[:5]
    if not top:
        return f"최근 {period}일 캐릭터 통계 없음."

    # 승률을 50% 기준으로 읽고 「데이터가 이상하다」고 답하던 걸 막는다.
    lines = [f"최근 {period}일 다이아+ 스쿼드 티어순 상위 5 (8팀이 겨루는 모드라 평균 승률은 12.5%):"]
    for i, c in enumerate(top, 1):
        lines.append(
            f"{i}. {c['name']} — 승률 {c['win_rate']:.1f}% / 픽률 {c['pick_rate']:.1f}%"
        )
    return "\n".join(lines)
