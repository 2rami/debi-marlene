"""개인별 /쿠폰 화면. 사용 표시는 자기 신고이며 게임 계정과 연동하지 않는다."""
import asyncio
from datetime import datetime, timedelta

import discord

from run.services.coupon_sources import KST, active_coupons, timestamp


def coupon_text(coupon):
    reward = discord.utils.escape_markdown(coupon.get("reward") or "보상은 공식 공지를 확인해 주세요.")[:600]
    expiry = int(timestamp(coupon["expires_at"]).timestamp())
    return (f"### `{coupon['code']}`\n{reward}\n"
            f"마감 <t:{expiry}:f> · <t:{expiry}:R>\n"
            f"[공식 공지]({coupon['source_url']})")


def format_sticky(coupons):
    lines = ["**이터널 리턴 · 사용 기간 내 쿠폰**"]
    if not coupons:
        lines.append("현재 확인된 사용 기간 내 쿠폰이 없어요.")
    for coupon in coupons:
        text = coupon_text(coupon)
        if len("\n\n".join(lines)) + len(text) > 1650:
            lines.append("전체 목록은 `/쿠폰`에서 확인해 주세요.")
            break
        lines.append(text)
    lines.append("`/쿠폰`에서 최신 목록과 내 사용 표시를 확인하세요.\n"
                 "게임 내 [옵션] → [서비스] → [쿠폰] · 계정당 1회")
    return "\n\n".join(lines)


class CouponView(discord.ui.LayoutView):
    PAGE_SIZE = 4

    def __init__(self, user_id, state, used, *, page=0, show_used=False):
        super().__init__(timeout=300)
        self.user_id, self.state, self.used = user_id, state, used
        self.page, self.show_used = page, show_used
        self.build()

    @classmethod
    async def create(cls, user_id):
        from run.services.coupon_service import coupon_state, used_coupons
        state, used = await asyncio.gather(asyncio.to_thread(coupon_state), asyncio.to_thread(used_coupons, user_id))
        return cls(user_id, state, used)

    async def interaction_check(self, interaction):
        if interaction.user.id == self.user_id:
            return True
        await interaction.response.send_message("내 쿠폰 목록은 `/쿠폰`으로 열어 주세요.", ephemeral=True)
        return False

    def build(self):
        self.clear_items()
        now = datetime.now(KST)
        all_items = active_coupons(self.state.get("items", []), now)
        is_used = lambda c: self.used.get(c["code"]) == c["expires_at"]
        visible = [c for c in all_items if self.show_used or not is_used(c)]
        pages = max(1, (len(visible) + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        self.page = min(max(self.page, 0), pages - 1)
        children = [discord.ui.TextDisplay(
            f"## 이터널 리턴 쿠폰\n사용 기간 내 {len(all_items)}개 · "
            f"내가 사용 표시한 쿠폰 {sum(is_used(c) for c in all_items)}개")]
        checked = timestamp(self.state.get("checked_at"))
        if checked is None:
            children.append(discord.ui.TextDisplay("아직 공식 공지 확인을 마치지 못했어요. 잠시 뒤 새로고침해 주세요."))
        else:
            note = f"마지막 수집 <t:{int(checked.timestamp())}:R>"
            if self.state.get("failed_sources") or now - checked > timedelta(hours=1):
                note += " · 갱신이 지연되어 이전에 확인한 목록을 보여드려요. 새 쿠폰이 빠져 있을 수 있어요."
            children.append(discord.ui.TextDisplay(note))
        if not visible:
            text = "기한 내 쿠폰을 모두 사용 표시했어요. ‘사용한 쿠폰도 보기’로 되돌릴 수 있어요." if all_items else "현재 확인된 사용 기간 내 쿠폰이 없어요."
            children.append(discord.ui.TextDisplay(text))
        for coupon in visible[self.page * self.PAGE_SIZE:(self.page + 1) * self.PAGE_SIZE]:
            used = is_used(coupon)
            button = discord.ui.Button(label="사용 표시 취소" if used else "사용했어요", style=discord.ButtonStyle.secondary)

            async def mark(interaction, selected=coupon, value=not used):
                await self.refresh(interaction, selected=selected, value=value)

            button.callback = mark
            children.append(discord.ui.Separator())
            children.append(discord.ui.Section(discord.ui.TextDisplay(coupon_text(coupon)), accessory=button))
        children.append(discord.ui.TextDisplay(
            "-# 게임 내 [옵션] → [서비스] → [쿠폰] · 계정당 1회\n"
            "-# 공식 공지의 기한 기준이며, 내 게임 계정의 사용 여부는 직접 표시해 주세요."))
        self.add_item(discord.ui.Container(*children, accent_colour=0x00C7CE))
        row = discord.ui.ActionRow()
        for label, delta, disabled in [("이전", -1, self.page == 0), ("다음", 1, self.page >= pages - 1)]:
            button = discord.ui.Button(label=label, disabled=disabled)

            async def move(interaction, step=delta):
                await self.refresh(interaction, page=self.page + step)

            button.callback = move
            row.add_item(button)
        refresh = discord.ui.Button(label="새로고침", style=discord.ButtonStyle.primary)
        refresh.callback = self.refresh
        row.add_item(refresh)
        toggle = discord.ui.Button(label="사용한 쿠폰 숨기기" if self.show_used else "사용한 쿠폰도 보기")

        async def toggle_used(interaction):
            await self.refresh(interaction, show_used=not self.show_used, page=0)

        toggle.callback = toggle_used
        row.add_item(toggle)
        self.add_item(row)
        self.add_item(discord.ui.TextDisplay(f"-# {self.page + 1} / {pages} 페이지 · 버튼이 만료되면 `/쿠폰`으로 다시 열어 주세요."))

    async def refresh(self, interaction, *, selected=None, value=True, page=None, show_used=None):
        from run.services.coupon_service import coupon_state, used_coupons, mark_used
        await interaction.response.defer()
        state = await asyncio.to_thread(coupon_state)
        if selected and any(c["code"] == selected["code"] and c["expires_at"] == selected["expires_at"]
                            for c in active_coupons(state.get("items", []))):
            await asyncio.to_thread(mark_used, self.user_id, selected, value)
        used = await asyncio.to_thread(used_coupons, self.user_id)
        view = CouponView(self.user_id, state, used, page=self.page if page is None else page,
                          show_used=self.show_used if show_used is None else show_used)
        await interaction.edit_original_response(view=view, allowed_mentions=discord.AllowedMentions.none())
        self.stop()

    async def on_error(self, interaction, error, item):
        print(f"[쿠폰] 화면 갱신 실패: {type(error).__name__}", flush=True)
        text = "쿠폰 목록이나 사용 표시를 저장하지 못했어요. 잠시 뒤 다시 시도해 주세요."
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True)
        else:
            await interaction.response.send_message(text, ephemeral=True)
