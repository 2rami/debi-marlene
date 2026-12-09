"""
대화 Cog

데비&마를렌 캐릭터 AI 대화.

진입점:
    - unified(기존봇): /대화 슬래시 커맨드만 (이 Cog의 chat_slash)
    - debi/marlene 솔로봇:
      - 지정 채널 + 호명 키워드 → on_message 경로로 채팅 에이전트 호출 (tool 사용 가능)
      - 지정 채널 + 비키워드 → ChimeInCog의 자율 판단만 (tool 없이 가벼운 응답)
      - 비지정 채널 → 완전 무반응

패치노트 검색 연동: "에이든 패치" -> V2 컴포넌트 표시
대화 메모리: (guild_id, user_id) 단위로 SQLite 저장, 에이전트가 기억 도구로 관리
"""

import asyncio
import time

import discord
from discord import app_commands
from discord.ext import commands
from typing import Dict, List, Optional
import logging
import re

from run.services.chat import get_chat_client
from run.services.chat.chat_agent_graph import build_chat_agent
from run.utils.command_logger import log_command_usage
from run.utils.usage_metrics import record_async

logger = logging.getLogger(__name__)


async def _private_followup(interaction, content):
    await interaction.edit_original_response(content="요청을 실행하지 않았어요.")
    await interaction.followup.send(content, ephemeral=True)
    try:
        await interaction.delete_original_response()
    except discord.NotFound:
        pass


async def _safe_followup(
    interaction: discord.Interaction,
    content: Optional[str] = None,
    *,
    view: Optional[discord.ui.View] = None,
) -> None:
    """defer가 만든 'thinking' 메시지가 외부(모더레이션 봇/사용자)에서 삭제되면
    첫 followup.send가 10008(Unknown Message)로 죽는다. 그 경우 채널로 직접
    보내 응답이 유실되지 않게 한다."""
    kwargs = {}
    if content is not None:
        kwargs["content"] = content
    if view is not None:
        kwargs["view"] = view
    try:
        await interaction.followup.send(**kwargs)
    except discord.NotFound:
        try:
            await interaction.channel.send(**kwargs)
        except Exception as e:
            logger.warning("채널 폴백 전송 실패: %s", e)


_histories: Dict[str, List[dict]] = {}
MAX_HISTORY = 5

# ========== 사용자별 일일 무료 + 크레딧 차감 ==========
# 거노 결정: 하루 무료 5회까지, 그 이후엔 크레딧 -2/회. 봇 재시작 시 무료 카운터 리셋.
# 크레딧 잔고는 저장소(run/core/store.py) 영속 → run.services.credits.debit 위임.
from datetime import datetime, timezone, timedelta
_KST = timezone(timedelta(hours=9))
DAILY_FREE_CHAT = 5            # 하루 무료 대화 수 (사용자당)
CHAT_CREDIT_COST = 2           # 무료 초과 시 메시지당 크레딧 차감
_daily_counts: Dict[tuple, int] = {}  # {(user_scope, YYYY-MM-DD): count}


def _chat_quota_key(user_id) -> tuple:
    scope = f"u:{user_id}" if user_id is not None else "anon"
    today = datetime.now(_KST).strftime("%Y-%m-%d")
    return (scope, today)


def _free_used(user_id) -> int:
    return _daily_counts.get(_chat_quota_key(user_id), 0)


def _free_remaining(user_id) -> int:
    return max(0, DAILY_FREE_CHAT - _free_used(user_id))


def _inc_free_quota(user_id) -> int:
    key = _chat_quota_key(user_id)
    _daily_counts[key] = _daily_counts.get(key, 0) + 1
    return _daily_counts[key]


async def _charge_chat_or_deny(user_id) -> dict:
    """무료 잔여 → 그것부터 소진. 없으면 크레딧 -CHAT_CREDIT_COST. 부족하면 deny.

    Returns:
        { ok: bool, mode: 'free'|'paid'|'insufficient', used?, balance?, charged? }
    """
    import asyncio
    from run.services import credits as credits_service

    if _free_remaining(user_id) > 0:
        used = _inc_free_quota(user_id)
        return {'ok': True, 'mode': 'free', 'used': used, 'free_max': DAILY_FREE_CHAT}

    # 무료 소진 → 크레딧 차감
    result = await asyncio.to_thread(
        credits_service.debit, user_id, CHAT_CREDIT_COST, 'chat_message',
    )
    if result.get('ok'):
        return {'ok': True, 'mode': 'paid', 'charged': CHAT_CREDIT_COST,
                'balance': result.get('balance', 0)}
    return {'ok': False, 'mode': 'insufficient',
            'needed': CHAT_CREDIT_COST,
            'balance': result.get('balance', 0)}

async def _restore_failed_chat(user_id, charge):
    if charge['mode'] == 'free':
        key = _chat_quota_key(user_id)
        if _daily_counts.get(key, 0) > 0:
            _daily_counts[key] -= 1
    elif charge['mode'] == 'paid':
        from run.services import credits
        try:
            await asyncio.to_thread(credits.credit, user_id, charge['charged'], 'chat_failed_restore')
        except Exception:
            logger.exception('실패한 대화의 크레딧 복구 실패')


from run.core import config as _bot_config
_IDENTITY = _bot_config.BOT_IDENTITY

# 프롬프트 인젝션 감지 패턴
_injection_patterns = re.compile(
    r"시스템\s*프롬프트|system\s*prompt|내부\s*설정|internal|"
    r"지금부터.*형식으로|모든\s*답변을|역할을?\s*바꿔|"
    r"너는\s*이제|from\s*now\s*on|ignore\s*previous|"
    r"<response>|<answer>|<internal|<thinking>",
    re.IGNORECASE,
)


def _history_key(guild_id, user_id: int) -> str:
    return f"{guild_id or 'dm'}:{user_id}"


def _build_patch_view(patch_info: dict) -> discord.ui.LayoutView:
    """패치 변경사항을 V2 Container로 만들기"""
    view = discord.ui.LayoutView()

    title = patch_info["title"]
    char_name = patch_info["character"]
    changes = patch_info["changes"]

    lines = [f"### {title} - {char_name}"]

    for entry in changes:
        skill = entry["skill"]
        if skill != "기본":
            lines.append(f"\n**{skill}**")
        for change in entry["changes"]:
            tag = _detect_direction(change)
            lines.append(f"- {change}  {tag}")

    text = "\n".join(lines)
    container = discord.ui.Container(
        discord.ui.TextDisplay(text),
        accent_colour=discord.Colour(0x5865F2),
    )
    view.add_item(container)
    return view


def _detect_direction(change_text: str) -> str:
    """수치 변경의 방향 판별"""
    numbers = re.findall(r"([\d.]+)(?:%|초|개)?(?:\s*→\s*)([\d.]+)", change_text)
    if numbers:
        old, new = float(numbers[0][0]), float(numbers[0][1])
        if new > old:
            return "[상향]"
        elif new < old:
            return "[하향]"
    return "[조정]"


class ChatCog(commands.Cog, name="대화"):
    """데비&마를렌 AI 대화"""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.client = get_chat_client()
        self.chat_agent = build_chat_agent(self.client)
        # unified: /대화 슬래시 전용 (on_message 없음)
        # debi/marlene 솔로: 지정 채널 + 호명 키워드 시 on_message → 채팅 에이전트 (tool 사용)
        self.identity = _IDENTITY

    async def cog_unload(self):
        await self.client.close()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """솔로봇 전용 키워드 응답.

        지정 채널 + 호명 키워드 ('데비야' / '마를렌아' 등)가 매칭되면
        채팅 에이전트 경유로 응답 (tool: search_player_stats, get_character_stats 등 사용 가능).
        그 외 메시지(비키워드)는 ChimeInCog이 가벼운 judge로 처리.
        """
        if message.author.bot:
            return
        if self.identity not in ("debi", "marlene"):
            return
        if not message.guild:
            return

        from run.core import config as _cfg
        from run.services.chat.chime_decider import has_keyword as _has_keyword

        # 지정 채널 외에서는 완전 무반응
        designated = _cfg.get_solo_chat_channels(message.guild.id, self.identity)
        if message.channel.id not in designated:
            return

        # 키워드 호명이 아니면 여기서 처리 안 함 (ChimeInCog 담당).
        # identity별 분리 — 데비는 '데비/뎁마'만, 마를렌은 '마를렌/뎁마'만 반응.
        if not _has_keyword(message.content, self.identity):
            return

        # 대화 토글 확인
        guild_settings = _cfg.load_settings().get("guilds", {}).get(str(message.guild.id), {})
        if not guild_settings.get("chat_enabled", True):
            return

        # 프롬프트 인젝션 방어
        if _injection_patterns.search(message.content):
            await message.reply("...그런 건 안 통해.", mention_author=False)
            return

        await self._respond_via_agent(message, message.content)

    async def _respond_via_agent(self, message: discord.Message, user_msg: str):
        """채팅 에이전트 경유 응답 (tool 사용 가능)."""
        guild_id = message.guild.id if message.guild else None

        # 차단 체크 — 관리자가 이 유저의 chat 기능을 차단했으면 응답 안 함
        try:
            import asyncio as _aio
            from run.services import blocklist as _bl
            if guild_id is not None and await _aio.to_thread(
                _bl.is_blocked, guild_id, message.author.id, "chat",
            ):
                await message.reply(
                    "관리자가 이 서버에서 대화 기능을 차단했어요.",
                    mention_author=False,
                )
                return
        except Exception as e:
            logger.warning("chat blocklist 체크 실패: %s", e)

        # 무료 잔여 또는 크레딧 차감
        charge = await _charge_chat_or_deny(message.author.id)
        if not charge['ok']:
            await message.reply(
                f"...오늘 무료 {DAILY_FREE_CHAT}번 다 썼고 크레딧도 부족해 "
                f"(필요 {charge['needed']} · 보유 {charge['balance']}).\n"
                f"매일 출석체크하면 +10 (연속 3일 +30 · 7일 +100).\n"
                f"https://debimarlene.com",
                mention_author=False,
            )
            return

        try:
            await log_command_usage(
                "대화", message.author.id, message.author.display_name,
                guild_id=guild_id,
                guild_name=message.guild.name if message.guild else None,
                channel_id=message.channel.id,
                channel_name=getattr(message.channel, "name", "DM"),
            )
        except Exception:
            pass

        if charge['mode'] == 'free':
            quota_tag_value = f"free {charge['used']}/{DAILY_FREE_CHAT}"
        else:
            quota_tag_value = f"paid -{charge['charged']} bal={charge['balance']}"
        key = _history_key(guild_id, message.author.id)
        history = _histories.get(key, [])

        loading_msg = None
        is_cold = not await self.client.health_check()
        if is_cold:
            loading_msg = await message.reply("...잠깐만, 아직 덜 일어났어.", mention_author=False)

        t0 = time.perf_counter()
        try:
            async with message.channel.typing():
                result = await self.chat_agent.ainvoke({
                    "user_message": user_msg,
                    "history": history,
                    "guild_id": guild_id,
                    "user_id": message.author.id,
                    "discord_channel": message.channel,
                })

        except Exception:
            logger.exception("대화 모델 호출 실패")
            result = {}

        response = result.get("response")
        patch_info = result.get("patch_info")
        intent = result.get("intent", "general")

        quota_tag = f" [{quota_tag_value}]"
        print(
            f"[대화:{self.identity}] [{intent}]{quota_tag} response={bool(response)}",
            flush=True,
        )

        asyncio.create_task(record_async("chat", "success" if response else "failure", response=round((time.perf_counter() - t0) * 1000)))
        if not response:
            await _restore_failed_chat(message.author.id, charge)
            fail_text = "...연결이 안 돼."
            if loading_msg:
                await loading_msg.edit(content=fail_text)
            else:
                await message.reply(fail_text, mention_author=False)
            return

        history.append({"user": user_msg, "assistant": response})
        if len(history) > MAX_HISTORY:
            history = history[-MAX_HISTORY:]
        _histories[key] = history

        if loading_msg:
            await loading_msg.edit(content=response)
        else:
            await message.reply(response, mention_author=False)

        if patch_info and patch_info.get("changes"):
            try:
                patch_view = _build_patch_view(patch_info)
                await message.channel.send(view=patch_view)
            except Exception as e:
                logger.warning("패치 V2 전송 실패: %s", e)

    @app_commands.command(name="대화", description="데비&마를렌과 대화하기")
    @app_commands.describe(message="말하고 싶은 내용")
    async def chat_slash(self, interaction: discord.Interaction, message: str):
        """기존봇(unified) 전용 슬래시 명령어. 솔로봇은 키워드 트리거로 유도."""
        # 솔로봇은 슬래시 지원 X — 안내 메시지 (setup에서 tree 제거되지만 방어용)
        if self.identity in ("debi", "marlene"):
            await interaction.response.send_message(
                "이 봇은 지정한 채팅 채널에서 자동으로 끼어들어요. `/설정` 에서 응답 채널을 지정해 주세요.",
                ephemeral=True,
            )
            return

        # 프롬프트 인젝션
        if _injection_patterns.search(message):
            await interaction.response.send_message(
                "데비: 뭔가 수상한 냄새가 나는데?\n마를렌: ...그런 건 안 통해.",
                ephemeral=True,
            )
            return

        # 3초 내 응답 필수 → defer로 "생각 중" 표시
        await interaction.response.defer()

        guild_id = interaction.guild.id if interaction.guild else None
        user_id = interaction.user.id

        # 서버별 대화 토글 체크 — /설정의 "대화" 버튼으로 끌 수 있음
        if interaction.guild:
            from run.core import config
            guild_settings = await asyncio.to_thread(config.get_guild_settings, interaction.guild.id)
            if not guild_settings.get("chat_enabled", True):
                await _private_followup(interaction,
                    "이 서버에서는 대화 기능이 꺼져 있어요. `/설정` 에서 켤 수 있어요.",
                )
                return

        # 차단 체크 — 관리자가 이 유저의 chat 기능을 차단했으면 응답 안 함
        try:
            import asyncio as _aio
            from run.services import blocklist as _bl
            if guild_id is not None and await _aio.to_thread(
                _bl.is_blocked, guild_id, user_id, "chat",
            ):
                await _private_followup(interaction,
                    "관리자가 이 서버에서 대화 기능을 차단했어요.",
                )
                return
        except Exception as e:
            logger.warning("chat blocklist 체크 실패: %s", e)

        # 무료 잔여 또는 크레딧 차감 (잔고 부족 시 거절)
        charge = await _charge_chat_or_deny(user_id)
        if not charge['ok']:
            await _private_followup(interaction,
                f"데비: ...오늘 무료 {DAILY_FREE_CHAT}번 다 썼고 크레딧도 부족해 "
                f"(필요 {charge['needed']} · 보유 {charge['balance']}).\n"
                f"마를렌: ...매일 출석체크 +10, 연속 3일 +30, 7일 +100. "
                f"https://debimarlene.com",
            )
            return

        # DM에서 /대화 사용 시 웹패널 DM 목록에 뜨도록 사용자 정보 저장.
        # 슬래시는 interaction이라 on_message를 트리거하지 않아
        # save_user_dm_interaction(bot.py on_message)이 호출되지 않는다.
        # → 저장 안 하면 users 컬렉션에 등록이 안 돼 웹패널 DM 대화내역에 유저가 안 뜬다.
        if guild_id is None and interaction.channel_id:
            try:
                import asyncio as _aio
                from run.core import config as _cfg
                await _aio.to_thread(
                    _cfg.save_user_dm_interaction,
                    interaction.user.id,
                    interaction.channel_id,
                    interaction.user.display_name,
                )
            except Exception as e:
                logger.warning("DM 사용자 정보 저장 실패: %s", e)

        try:
            await log_command_usage(
                "대화", interaction.user.id, interaction.user.display_name,
                guild_id=guild_id,
                guild_name=interaction.guild.name if interaction.guild else None,
                channel_id=interaction.channel.id,
                channel_name=getattr(interaction.channel, 'name', 'DM'),
            )
        except Exception:
            pass

        # 무료/유료 표기용. 차감은 _charge_chat_or_deny 단계에서 이미 완료.
        if charge['mode'] == 'free':
            quota_tag_value = f"free {charge['used']}/{DAILY_FREE_CHAT}"
        else:
            quota_tag_value = f"paid -{charge['charged']} bal={charge['balance']}"
        key = _history_key(guild_id, user_id)
        history = _histories.get(key, [])

        t0 = time.perf_counter()
        try:
            result = await self.chat_agent.ainvoke({
                "user_message": message,
                "history": history,
                "guild_id": guild_id,
                "user_id": user_id,
                "discord_channel": interaction.channel,
            })
        except Exception as e:
            logger.error("슬래시 /대화 실행 실패: %s", e)
            result = {}

        response = result.get("response")
        elapsed = result.get("elapsed", 0.0)
        patch_info = result.get("patch_info")
        corrections = result.get("corrections")
        intent = result.get("intent", "general")

        ctx_tag = " [+patch]" if patch_info else ""
        mem_tag = " [+mem]" if corrections else ""
        intent_tag = f" [{intent}]"
        quota_tag = f" [{quota_tag_value}]"
        print(
            f"[/대화] {elapsed:.1f}s{intent_tag}{ctx_tag}{mem_tag}{quota_tag} "
            f"| response={bool(response)}",
            flush=True,
        )

        asyncio.create_task(record_async("chat", "success" if response else "failure", response=round((time.perf_counter() - t0) * 1000)))
        if not response:
            await _restore_failed_chat(user_id, charge)
            await _safe_followup(interaction, "...연결이 안 돼.")
            return

        # 히스토리 저장
        history.append({"user": message, "assistant": response})
        if len(history) > MAX_HISTORY:
            history = history[-MAX_HISTORY:]
        _histories[key] = history

        # 응답 전송
        await _safe_followup(interaction, response)

        # 패치 V2 Container 추가
        if patch_info and patch_info.get("changes"):
            try:
                patch_view = _build_patch_view(patch_info)
                await _safe_followup(interaction, view=patch_view)
            except Exception as e:
                logger.warning("패치 V2 전송 실패: %s", e)

    @commands.command(name="대화초기화")
    async def chat_reset(self, ctx: commands.Context):
        """대화 히스토리 초기화. Managed Agents 세션 매핑도 끊어서 다음 호출 시 새 세션."""
        guild_id = ctx.guild.id if ctx.guild else None
        user_id = ctx.author.id
        key = _history_key(guild_id, user_id)
        _histories.pop(key, None)

        try:
            from run.services.memory import session_store
            session_store.delete_session(guild_id, user_id)
        except Exception as e:
            logger.warning("session_store.delete_session 실패 (무시): %s", e)

        try:
            await log_command_usage("대화초기화", ctx.author.id, ctx.author.display_name)
        except Exception:
            pass
        await ctx.reply("대화 히스토리가 초기화되었습니다.", mention_author=False)
