"""Offline tests; never start the bot or open its production database."""
import asyncio
import copy
import json
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from run.services.coupon_sources import KST, CouponSources, active_coupons, parse_coupons, parse_expiry
from run.services import coupon_service as service

NOW = datetime(2026, 12, 9, 10, tzinfo=KST)
PUBLISHED = datetime(2026, 11, 19, 15, 10, tzinfo=KST)
URL = "https://playeternalreturn.com/posts/news/3973?hl=ko-KR"
BODY = (Path(__file__).parent / "fixtures/coupons/season_start.html").read_text()


def coupon():
    return parse_coupons(BODY, URL, PUBLISHED, NOW)[0]


def test_real_official_markup():
    row = coupon()
    assert row["code"] == "S13GLORYSTART"
    assert row["expires_at"] == "2026-12-17T09:00:00+09:00"
    assert "200 이벤트 NP" in row["reward"]
    assert active_coupons([row], NOW) == [row]
    assert active_coupons([row], datetime(2026, 12, 17, 9, tzinfo=KST)) == []


@pytest.mark.parametrize("text", ["12월 17일 점검 전", "상시", "12월 17일", "12월 17일 09:00 UTC",
                                      "12월 32일 09:00", "11월 1일 09:00", "12월 17일 오후 09:00",
                                      "12월 1일 09:00 ~ 12월 17일 09:00"])
def test_ambiguous_expiry_is_not_active(text):
    assert parse_expiry(text, PUBLISHED) is None


def test_year_rollover_uses_publication_not_current_year():
    assert parse_expiry("1월 2일 23:59", datetime(2026, 12, 30, tzinfo=KST)).year == 2027
    assert parse_expiry("2026.12.17(목) 09:00 (KST)", PUBLISHED).year == 2026
    assert not active_coupons([coupon()], datetime(2027, 12, 1, tzinfo=KST))


def test_unknown_and_legacy_expiry_hidden_and_sorted():
    later = dict(coupon(), code="LATER", expires_at="2026-12-20T09:00:00+09:00")
    assert [c["code"] for c in active_coupons([later, {"code": "LEGACY", "expiry": "상시"}, coupon()], NOW)] == ["S13GLORYSTART", "LATER"]


@pytest.mark.asyncio
async def test_all_sources_fail_retains_cache_and_original_check_time():
    collector = CouponSources()
    collector._get = AsyncMock(side_effect=OSError("offline"))
    result = await collector.fetch([coupon()], NOW)
    assert result["items"] == [coupon()]
    assert result["checked_at"] is None
    assert result["failed_sources"]


@pytest.mark.asyncio
async def test_official_correction_replaces_old_code_and_unrelated_cache_survives():
    collector = CouponSources()
    collector.official = AsyncMock(return_value={3973: PUBLISHED})
    async def get(session, url, **kwargs):
        if "steamcommunity" in url:
            raise OSError("offline")
        return BODY.replace("S13GLORYSTART", "CORRECTEDCODE")
    collector._get = get
    other = dict(coupon(), code="OTHERCODE", source_url="https://example.invalid/old")
    result = await collector.fetch([coupon(), other], NOW)
    assert {c["code"] for c in result["items"]} == {"CORRECTEDCODE", "OTHERCODE"}


@pytest.mark.asyncio
async def test_missing_body_retains_cache_but_reports_partial():
    collector = CouponSources()
    collector.official = AsyncMock(return_value={3973: PUBLISHED})
    collector._get = AsyncMock(return_value="<html>maintenance</html>")
    result = await collector.fetch([coupon()], NOW)
    assert result["items"] == [coupon()]
    assert result["failed_sources"]


@pytest.mark.asyncio
async def test_empty_confirmed_source_removes_old_code():
    collector = CouponSources()
    collector.official = AsyncMock(return_value={3973: PUBLISHED})
    async def get(session, url, **kwargs):
        if "steamcommunity" in url:
            return "<rss><channel /></rss>"
        return '<div class="er-article-detail__content">쿠폰이 철회되었습니다.</div>'
    collector._get = get
    result = await collector.fetch([coupon()], NOW)
    assert result["items"] == []
    assert result["failed_sources"] == []


@pytest.mark.asyncio
async def test_newest_duplicate_wins():
    collector = CouponSources()
    collector.official = AsyncMock(return_value={3973: PUBLISHED, 3900: PUBLISHED - timedelta(days=5)})
    async def get(session, url, **kwargs):
        if "steamcommunity" in url:
            return "<rss><channel /></rss>"
        return BODY if "3973" in url else BODY.replace("12월 17일", "12월 10일")
    collector._get = get
    result = await collector.fetch([], NOW)
    assert len(result["items"]) == 1
    assert result["items"][0]["expires_at"] == "2026-12-17T09:00:00+09:00"


@pytest.mark.asyncio
async def test_expiry_updates_sticky_to_empty_even_when_offline(monkeypatch):
    expired = dict(coupon(), expires_at="2000-01-01T00:00:00+09:00")
    old = {"items": [expired], "checked_at": NOW.isoformat()}
    monkeypatch.setattr(service, "coupon_state", lambda: old)
    monkeypatch.setattr(service.config, "save_global_setting", Mock(return_value=True))
    checker = service.CouponService(None)
    checker.fetch_coupons = AsyncMock(return_value={"items": [expired], "checked_at": None, "failed_sources": ["official"]})
    checker.update_sticky_messages = AsyncMock(return_value=True)
    await checker.check_coupons()
    checker.update_sticky_messages.assert_awaited_once_with([])
    assert checker._last_hash


@pytest.mark.asyncio
async def test_failed_save_does_not_advance_or_notify(monkeypatch):
    monkeypatch.setattr(service, "coupon_state", lambda: {})
    monkeypatch.setattr(service.config, "save_global_setting", lambda *a: False)
    checker = service.CouponService(None)
    checker.fetch_coupons = AsyncMock(return_value={"items": [], "checked_at": NOW.isoformat()})
    checker.update_sticky_messages = AsyncMock()
    with pytest.raises(RuntimeError):
        await checker.check_coupons()
    checker.update_sticky_messages.assert_not_called()
    assert checker._last_hash is None


@pytest.mark.asyncio
async def test_sticky_failure_does_not_delete_old_message_or_advance(monkeypatch):
    settings = {"guilds": {"1": {"notification_settings": {"coupon": {"enabled": True, "channelId": "2"}},
                               "sticky_messages": [{"id": "coupon_1", "lastMessageId": "3", "content": "old"}]}}}
    monkeypatch.setattr(service.config, "load_settings", lambda *a: copy.deepcopy(settings))
    channel = SimpleNamespace(send=AsyncMock(side_effect=RuntimeError("permission")), fetch_message=AsyncMock())
    checker = service.CouponService(SimpleNamespace(get_channel=lambda _: channel))
    checker.format_coupon_message = lambda c: "new"
    assert await checker.update_sticky_messages([]) is False
    channel.fetch_message.assert_not_called()


def test_usage_marks_are_per_user_and_per_coupon_lifetime(monkeypatch, tmp_path):
    from run.core import store
    monkeypatch.setenv("STORE_CREATE", "1")
    monkeypatch.setattr(store, "DB_PATH", str(tmp_path / "coupons.db"))
    monkeypatch.setattr(store, "_schema_ready_pid", None)
    service.mark_used(1, coupon())
    assert service.used_coupons(1)["S13GLORYSTART"] == coupon()["expires_at"]
    assert service.used_coupons(2) == {}
    service.mark_used(1, dict(coupon(), code="ANOTHER"))
    service.mark_used(1, coupon(), False)
    assert service.used_coupons(1)["S13GLORYSTART"] is None
    assert service.used_coupons(1)["ANOTHER"] == coupon()["expires_at"]
    store.conn().close()
    store._local.conn = None


@pytest.mark.asyncio
async def test_view_pagination_limits_and_usage_toggle(monkeypatch):
    from run.views import coupon_view as view
    now = datetime.now(KST)
    row = dict(coupon(), expires_at=(now + timedelta(days=1)).isoformat())
    items = [dict(row, code=f"CODE{i}", reward="x" * 1000) for i in range(17)]
    state = {"items": items, "checked_at": now.isoformat(), "failed_sources": []}
    used = {"CODE0": row["expires_at"]}
    v = view.CouponView(1, state, used)
    payload = json.dumps(v.to_components(), ensure_ascii=False)
    assert "`CODE0`" not in payload
    assert v.total_children_count <= 40
    assert len([c for c in v.walk_children() if isinstance(c, view.discord.ui.TextDisplay)]) < 15
    assert sum(len(c.content) for c in v.walk_children() if isinstance(c, view.discord.ui.TextDisplay)) <= 4000
    all_view = view.CouponView(1, state, used, show_used=True)
    assert "`CODE0`" in json.dumps(all_view.to_components(), ensure_ascii=False)
    assert len(view.format_sticky(items)) <= 2000
    interaction = SimpleNamespace(user=SimpleNamespace(id=2), response=SimpleNamespace(send_message=AsyncMock()))
    assert await v.interaction_check(interaction) is False


@pytest.mark.asyncio
async def test_view_refresh_acknowledges_and_persists_mark(monkeypatch):
    from run.views.coupon_view import CouponView
    row = dict(coupon(), expires_at=(datetime.now(KST) + timedelta(days=1)).isoformat())
    state = {"items": [row], "checked_at": NOW.isoformat()}
    monkeypatch.setattr(service, "coupon_state", lambda: state)
    monkeypatch.setattr(service, "used_coupons", lambda _: {row["code"]: row["expires_at"]})
    marker = Mock()
    monkeypatch.setattr(service, "mark_used", marker)
    interaction = SimpleNamespace(response=SimpleNamespace(defer=AsyncMock()), edit_original_response=AsyncMock())
    view = CouponView(1, state, {})
    await view.refresh(interaction, selected=row)
    marker.assert_called_once_with(1, row, True)
    interaction.response.defer.assert_awaited_once()
    new_view = interaction.edit_original_response.call_args.kwargs["view"]
    assert "모두 사용 표시" in json.dumps(new_view.to_components(), ensure_ascii=False)


@pytest.mark.asyncio
async def test_successful_channel_not_notified_twice(monkeypatch):
    settings = {"guilds": {"1": {"notification_settings": {"coupon": {"enabled": True, "channelId": "2"}},
                               "sticky_messages": [{"id": "coupon_1", "lastMessageId": "3", "channelId": "2", "content": "same"}]}}}
    monkeypatch.setattr(service.config, "load_settings", lambda *a: copy.deepcopy(settings))
    channel = SimpleNamespace(send=AsyncMock(), fetch_message=AsyncMock())
    checker = service.CouponService(SimpleNamespace(get_channel=lambda _: channel))
    checker.format_coupon_message = lambda c: "same"
    assert await checker.update_sticky_messages([])
    channel.send.assert_not_called()


@pytest.mark.asyncio
async def test_cold_start_failure_does_not_publish_empty_list(monkeypatch):
    monkeypatch.setattr(service, "coupon_state", lambda: {})
    monkeypatch.setattr(service.config, "save_global_setting", Mock(return_value=True))
    checker = service.CouponService(None)
    checker.fetch_coupons = AsyncMock(return_value={"items": [], "checked_at": None, "failed_sources": ["all"]})
    checker.update_sticky_messages = AsyncMock()
    await checker.check_coupons()
    checker.update_sticky_messages.assert_not_called()


@pytest.mark.asyncio
async def test_utility_cog_registers_and_serves_coupon_command(monkeypatch):
    # Load this cog alone: unrelated AI/voice cogs have external initialization.
    import importlib.util
    import discord
    from discord.ext import commands
    from run.views.coupon_view import CouponView
    path = Path(__file__).parents[1] / "run/cogs/utility.py"
    spec = importlib.util.spec_from_file_location("coupon_utility_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    bot = commands.Bot(command_prefix="!", intents=discord.Intents.none())
    cog = module.UtilityCog(bot)
    await bot.add_cog(cog)
    command = bot.tree.get_command("쿠폰")
    assert command is not None
    monkeypatch.setattr(service, "coupon_state", lambda: {"items": [], "checked_at": NOW.isoformat()})
    monkeypatch.setattr(service, "used_coupons", lambda _: {})
    interaction = SimpleNamespace(user=SimpleNamespace(id=1), response=SimpleNamespace(defer=AsyncMock()),
                                  followup=SimpleNamespace(send=AsyncMock()))
    await command.callback(cog, interaction)
    interaction.response.defer.assert_awaited_once_with(ephemeral=True)
    assert isinstance(interaction.followup.send.call_args.kwargs["view"], CouponView)
    assert interaction.followup.send.call_args.kwargs["ephemeral"]
    await bot.close()
