"""공식 쿠폰 수집·저장·구독 채널 갱신. 실패해도 직전 확인 목록을 보존한다."""

import asyncio
import hashlib
import json
import discord
from discord.ext import tasks
from run.core import config
from run.services.coupon_sources import CouponSources, active_coupons


def coupon_state():
    return config.get_global_setting("coupons_state") or {}


def used_coupons(user_id):
    snap = config.get_db().collection("coupon_users").document(str(user_id)).get()
    return (snap.to_dict() or {}) if snap.exists else {}


def mark_used(user_id, coupon, used=True):
    # Separate collection and merge one code: never overwrite unrelated user settings.
    config.get_db().collection("coupon_users").document(str(user_id)).set(
        {coupon["code"]: coupon["expires_at"] if used else None}, merge=True)


class CouponService:
    def __init__(self, bot):
        self.bot = bot
        self._last_hash = None

    async def fetch_coupons(self, previous):
        return await CouponSources().fetch(previous)

    def format_coupon_message(self, coupons):
        from run.views.coupon_view import format_sticky
        return format_sticky(coupons)

    async def update_sticky_messages(self, coupons: list[dict]):
        """쿠폰이 변경되면 모든 구독 채널에 알림 전송 + 고정 메시지 등록."""
        settings = await asyncio.to_thread(config.load_settings, True)
        content = self.format_coupon_message(coupons)

        changed = False
        all_sent = True

        for guild_id, guild_data in settings.get("guilds", {}).items():
            notif = guild_data.get("notification_settings", {})
            coupon_config = notif.get("coupon", {})

            if not coupon_config.get("enabled") or not coupon_config.get("channelId"):
                continue

            channel_id_str = str(coupon_config["channelId"])
            channel = self.bot.get_channel(int(channel_id_str))
            if not channel:
                all_sent = False
                continue

            # 이전 고정 메시지 삭제 (sticky_messages에서)
            sticky_messages = guild_data.get("sticky_messages", [])
            old_sticky = None
            for sm in sticky_messages:
                if sm.get("id") == f"coupon_{guild_id}":
                    old_sticky = sm
                    break

            if (old_sticky and old_sticky.get("content") == content and old_sticky.get("lastMessageId")
                    and str(old_sticky.get("channelId")) == channel_id_str):
                continue

            # 새 메시지 전송 (알림 울리게 - 갱신 알림)
            try:
                new_msg = await channel.send(content, allowed_mentions=discord.AllowedMentions.none())
            except Exception as e:
                print(f"[쿠폰] 메시지 전송 실패 ({guild_id}): {e}", flush=True)
                all_sent = False
                continue

            if old_sticky and old_sticky.get("lastMessageId"):
                try:
                    old_msg = await channel.fetch_message(int(old_sticky["lastMessageId"]))
                    await old_msg.delete()
                except Exception:
                    pass

            # sticky_messages에 등록/갱신 (이후 _handle_sticky_message가 고정 유지)
            new_sticky = {
                "id": f"coupon_{guild_id}",
                "channelId": channel_id_str,
                "channelName": getattr(channel, "name", ""),
                "content": content,
                "enabled": True,
                "lastMessageId": str(new_msg.id),
            }

            if old_sticky:
                idx = sticky_messages.index(old_sticky)
                sticky_messages[idx] = new_sticky
            else:
                if "sticky_messages" not in guild_data:
                    settings["guilds"][guild_id]["sticky_messages"] = []
                settings["guilds"][guild_id]["sticky_messages"].append(new_sticky)

            changed = True

        if changed:
            if not await asyncio.to_thread(config.save_settings, settings, True):
                all_sent = False
        return all_sent

    async def check_coupons(self):
        previous = await asyncio.to_thread(coupon_state)
        result = await self.fetch_coupons(previous.get("items", []))
        if not result["checked_at"]:
            result["checked_at"] = previous.get("checked_at")
        # One atomic snapshot. A failed write must not advance the notification hash.
        if not await asyncio.to_thread(config.save_global_setting, "coupons_state", result):
            raise RuntimeError("쿠폰 목록 저장 실패")
        coupons = active_coupons(result["items"])
        # Hash reward, expiry and source too; freshness alone should not ping a channel.
        visible = [{k: c.get(k) for k in ("code", "reward", "expires_at", "source_url")} for c in coupons]
        current_hash = hashlib.sha256(json.dumps(visible, sort_keys=True).encode()).hexdigest()
        if not result["checked_at"]:
            return
        # Includes the transition to zero active codes, even during an upstream outage.
        if await self.update_sticky_messages(coupons):
            if not await asyncio.to_thread(config.save_global_setting, "coupons_hash", current_hash):
                raise RuntimeError("쿠폰 알림 상태 저장 실패")
            self._last_hash = current_hash
            print(f"[쿠폰] 사용 기간 내 쿠폰 {len(coupons)}개 갱신", flush=True)


# -- 전역 인스턴스 및 태스크 --

_coupon_service = None


@tasks.loop(minutes=30)
async def check_coupons_task():
    if _coupon_service:
        await _coupon_service.check_coupons()


def start_coupon_service(bot):
    """쿠폰 서비스를 초기화하고 태스크를 시작합니다."""
    global _coupon_service
    _coupon_service = CouponService(bot)

    # 마지막 알림 해시 복원
    settings = config.load_settings()
    _coupon_service._last_hash = settings.get("global", {}).get("coupons_hash")

    if not check_coupons_task.is_running():
        check_coupons_task.start()
    print("[완료] 쿠폰 서비스 시작 (30분 간격)", flush=True)

# 루프가 예외로 멈추면 조용히 죽는다 — 훅으로 알리고 되살린다.
from run.utils.task_guard import attach as _guard_task  # noqa: E402
_guard_task(check_coupons_task, "쿠폰 확인")
