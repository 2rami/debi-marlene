"""
음악 관련 UI - Components V2 (LayoutView)

Container + TextDisplay + Section + Separator로 구성된 음악 플레이어.
대기열이 버튼 아래에 표시됩니다.
"""

import asyncio
import discord
from discord import ui
from typing import List, Optional
import logging

from run.services.music.youtube_extractor import Song, format_duration

logger = logging.getLogger(__name__)

# 애플리케이션 커스텀 이모지 ID
EMOJI_PLAY = discord.PartialEmoji(name="ui_play", id=1481865511804600481)
EMOJI_PAUSE = discord.PartialEmoji(name="ui_pause", id=1481865513608024094)
EMOJI_SKIP = discord.PartialEmoji(name="ui_skip", id=1481865515332010098)
EMOJI_PREVIOUS = discord.PartialEmoji(name="ui_previous", id=1481865516959137975)
EMOJI_STOP = discord.PartialEmoji(name="ui_stop", id=1481865518892716096)

# 색상
COLOR_PLAYING = 0x1DB954
COLOR_PAUSED = 0xFFA500
COLOR_STOPPED = 0xFF0000
COLOR_QUEUED = 0x00FF00


def _build_queue_text(queue: List[Song], max_items: int = 5) -> str:
    """대기열 텍스트 생성"""
    if not queue:
        return "-# 대기열이 비어있습니다."
    lines = []
    for i, s in enumerate(queue[:max_items], 1):
        lines.append(f"`{i}.` {s.title} [{format_duration(s.duration)}]")
    if len(queue) > max_items:
        lines.append(f"... +{len(queue) - max_items}곡")
    return "\n".join(lines)


class MusicPlayerView(ui.LayoutView):
    """Components V2 음악 플레이어"""

    def __init__(self, guild_id: str, added_song: Song = None, added_position: int = None, stopped_song: Song = None):
        super().__init__(timeout=None)
        self.guild_id = guild_id
        self._added_song = added_song
        self._added_position = added_position
        self._stopped_song = stopped_song
        self._build()

    def _build(self):
        """현재 상태에 맞게 컴포넌트를 구성합니다."""
        self.clear_items()

        from run.services.music import MusicManager
        player = MusicManager.get_player(self.guild_id) if MusicManager.has_player(self.guild_id) else None
        song = player.current if player else None
        paused = player.is_paused() if player else False
        queue = player.get_queue() if player else []

        # player.current가 아직 없으면 added_song을 현재 곡으로 사용
        # (add_song 직후 _play_loop가 아직 시작 안 된 경우)
        if not song and self._added_song:
            song = self._added_song

        # 대기열에 추가된 경우 (2번째 이상 곡) 알림 표시
        if self._added_song and self._added_position and self._added_position > 1:
            added = self._added_song
            added_children = [
                ui.TextDisplay(f"### Added to Queue  #{self._added_position - 1}"),
            ]
            if added.thumbnail:
                added_children.append(
                    ui.Section(
                        ui.TextDisplay(f"**[{added.title}]({added.url})**"),
                        ui.TextDisplay(f"{format_duration(added.duration)}  |  {added.requester.display_name}"),
                        accessory=ui.Thumbnail(added.thumbnail),
                    )
                )
            else:
                added_children.append(ui.TextDisplay(f"**[{added.title}]({added.url})**"))
                added_children.append(ui.TextDisplay(f"{format_duration(added.duration)}  |  {added.requester.display_name}"))

            self.add_item(ui.Container(*added_children))

        # === 정지 상태 (stopped_song이 있을 때) ===
        if self._stopped_song and not song:
            s = self._stopped_song
            self.add_item(ui.TextDisplay("### Stopped"))
            if s.thumbnail:
                self.add_item(
                    ui.Section(
                        ui.TextDisplay(f"**[{s.title}]({s.url})**"),
                        ui.TextDisplay(f"{format_duration(s.duration)}  |  {s.requester.display_name}"),
                        accessory=ui.Thumbnail(s.thumbnail),
                    )
                )
            else:
                self.add_item(ui.TextDisplay(f"**[{s.title}]({s.url})**"))
                self.add_item(ui.TextDisplay(f"{format_duration(s.duration)}  |  {s.requester.display_name}"))

            # 곡 추가 버튼만 표시
            container = _PlayerContainer(
                self.guild_id,
                ui.ActionRow(
                    ui.Button(
                        label="곡 추가", style=discord.ButtonStyle.success,
                        custom_id="music_add",
                    ),
                ),
            )
            self.add_item(container)
            return

        # 재생 중인 곡이 없으면 간단 표시
        if not song:
            container = ui.Container(
                ui.TextDisplay("### Music"),
                ui.TextDisplay("재생 중인 음악이 없습니다."),
            )
            self.add_item(container)
            return

        # === 상단: top-level (Container 밖) - 곡 정보 ===
        status = "Paused" if paused else "Now Playing"

        self.add_item(ui.TextDisplay(f"### {status}"))
        if song.thumbnail:
            self.add_item(
                ui.Section(
                    ui.TextDisplay(f"**[{song.title}]({song.url})**"),
                    ui.TextDisplay(f"{format_duration(song.duration)}  |  {song.requester.display_name}"),
                    accessory=ui.Thumbnail(song.thumbnail),
                )
            )
        else:
            self.add_item(ui.TextDisplay(f"**[{song.title}]({song.url})**"))
            self.add_item(ui.TextDisplay(f"{format_duration(song.duration)}  |  {song.requester.display_name}"))

        # === 하단: Container 안 - 버튼 + 대기열 ===
        container_children = []

        # 버튼
        action_row = ui.ActionRow(
            ui.Button(
                emoji=EMOJI_PREVIOUS, label="처음",
                style=discord.ButtonStyle.secondary, custom_id="music_prev",
            ),
            ui.Button(
                emoji=EMOJI_PLAY if paused else EMOJI_PAUSE,
                label="재생" if paused else "일시정지",
                style=discord.ButtonStyle.primary, custom_id="music_pause",
            ),
            ui.Button(
                emoji=EMOJI_SKIP, label="스킵",
                style=discord.ButtonStyle.secondary, custom_id="music_skip",
            ),
            ui.Button(
                emoji=EMOJI_STOP, label="정지",
                style=discord.ButtonStyle.danger, custom_id="music_stop",
            ),
            ui.Button(
                label="곡 추가", style=discord.ButtonStyle.success,
                custom_id="music_add",
            ),
        )
        container_children.append(action_row)

        # 대기열
        container_children.append(ui.Separator(spacing=discord.SeparatorSpacing.small))
        queue_header = f"**Up Next ({len(queue)})**" if queue else "**Up Next**"
        container_children.append(ui.TextDisplay(queue_header))
        container_children.append(ui.TextDisplay(_build_queue_text(queue)))

        container = _PlayerContainer(self.guild_id, *container_children)
        self.add_item(container)


class AddSongModal(ui.Modal, title="곡 추가"):
    """YouTube URL 또는 검색어를 입력받는 Modal"""

    query = ui.TextInput(
        label="YouTube URL 또는 검색어",
        placeholder="https://youtube.com/watch?v=... 또는 노래 제목",
        style=discord.TextStyle.short,
        required=True,
        max_length=200,
    )

    def __init__(self, guild_id: str, message: discord.Message):
        super().__init__()
        self.guild_id = guild_id
        self._message = message

    async def on_submit(self, interaction: discord.Interaction):
        """Modal 제출 시 곡을 검색하고 대기열에 추가"""
        await interaction.response.defer()

        from run.services.music import MusicManager, YouTubeExtractor

        try:
            song = await YouTubeExtractor.extract_info(self.query.value, interaction.user)
            if not song:
                await interaction.followup.send("검색 결과를 찾을 수 없어요.", ephemeral=True)
                return

            player = MusicManager.get_player(self.guild_id)

            # 연결 안 되어있으면 유저의 음성 채널로 입장
            if not player.is_connected():
                if not interaction.user.voice:
                    await interaction.followup.send("먼저 음성 채널에 입장해주세요!", ephemeral=True)
                    return
                success = await player.join(interaction.user.voice.channel)
                if not success:
                    await interaction.followup.send("음성 채널에 입장할 수 없어요.", ephemeral=True)
                    return

            position = await player.add_song(song)

            if position == 1:
                await asyncio.sleep(0.3)

            # 메시지 업데이트
            view = MusicPlayerView(self.guild_id, added_song=song, added_position=position)
            try:
                await self._message.edit(view=view)
            except Exception:
                pass

        except Exception as e:
            logger.error(f"곡 추가 실패: {e}", exc_info=True)
            await interaction.followup.send(f"오류가 발생했어요: {str(e)}", ephemeral=True)


async def _safe_defer(interaction: discord.Interaction) -> None:
    # 봇이 잠깐 밀려 3초를 넘기면 토큰이 만료돼 10062 가 난다. 버튼 동작과 메시지 갱신은 그대로 이어간다
    try:
        await interaction.response.defer()
    except discord.NotFound:
        pass


class _PlayerContainer(ui.Container):
    """플레이어 컨테이너 - 버튼 인터랙션 처리"""

    def __init__(self, guild_id: str, *children, **kwargs):
        self.guild_id = guild_id
        super().__init__(*children, **kwargs)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        custom_id = interaction.data.get("custom_id", "")

        from run.services.music import MusicManager

        # 곡 추가 Modal
        if custom_id == "music_add":
            modal = AddSongModal(self.guild_id, interaction.message)
            await interaction.response.send_modal(modal)
            return False

        if not MusicManager.has_player(self.guild_id):
            await interaction.response.send_message("재생 중인 음악이 없어요!", ephemeral=True)
            return False

        player = MusicManager.get_player(self.guild_id)

        if custom_id == "music_prev":
            if player.current:
                player.queue.appendleft(player.current)
                await player.skip()
            await _safe_defer(interaction)

        elif custom_id == "music_pause":
            if player.is_paused():
                player.resume()
            else:
                player.pause()
            await _safe_defer(interaction)

        elif custom_id == "music_skip":
            if player.current:
                await player.skip()
            await _safe_defer(interaction)
            await asyncio.sleep(0.5)

        elif custom_id == "music_stop":
            stopped_song = await player.stop()
            await _safe_defer(interaction)
            # Stopped 상태로 뷰 업데이트
            view = MusicPlayerView(self.guild_id, stopped_song=stopped_song)
            try:
                await interaction.message.edit(view=view)
            except Exception:
                pass
            return False

        else:
            return True

        # 뷰 재구성 후 메시지 업데이트
        view = MusicPlayerView(self.guild_id)
        try:
            await interaction.message.edit(view=view)
        except Exception:
            pass

        return False


def create_error_view(message: str) -> ui.LayoutView:
    """에러 LayoutView"""
    view = ui.LayoutView(timeout=None)
    container = ui.Container(
        ui.TextDisplay("### Error"),
        ui.TextDisplay(message),
    )
    view.add_item(container)
    return view


# === 하위 호환용 (embed 방식) ===

def create_now_playing_embed(song: Song, queue: List[Song] = None) -> discord.Embed:
    """현재 재생 중인 곡 + 대기열 Embed (레거시)"""
    embed = discord.Embed(
        title="Now Playing",
        description=f"**[{song.title}]({song.url})**",
        color=COLOR_PLAYING
    )
    if song.thumbnail:
        embed.set_thumbnail(url=song.thumbnail)
    embed.add_field(name="재생 시간", value=format_duration(song.duration), inline=True)
    embed.add_field(name="요청자", value=song.requester.display_name, inline=True)
    if queue:
        queue_lines = []
        for i, s in enumerate(queue[:5], 1):
            queue_lines.append(f"`{i}.` {s.title} [{format_duration(s.duration)}]")
        if len(queue) > 5:
            queue_lines.append(f"... +{len(queue) - 5}곡")
        embed.add_field(name=f"Up Next ({len(queue)})", value="\n".join(queue_lines), inline=False)
    return embed


def create_added_to_queue_embed(song: Song, position: int, queue: List[Song] = None) -> discord.Embed:
    """대기열에 추가됨 Embed (레거시)"""
    if position == 0:
        title = "Now Playing"
        color = COLOR_PLAYING
    else:
        title = "Added to Queue"
        color = COLOR_QUEUED

    embed = discord.Embed(title=title, description=f"**[{song.title}]({song.url})**", color=color)
    if song.thumbnail:
        embed.set_thumbnail(url=song.thumbnail)
    embed.add_field(name="재생 시간", value=format_duration(song.duration), inline=True)
    if position > 0:
        embed.add_field(name="대기열 순서", value=f"#{position}", inline=True)
    embed.add_field(name="요청자", value=song.requester.display_name, inline=True)
    if queue:
        queue_lines = []
        for i, s in enumerate(queue[:5], 1):
            queue_lines.append(f"`{i}.` {s.title} [{format_duration(s.duration)}]")
        if len(queue) > 5:
            queue_lines.append(f"... +{len(queue) - 5}곡")
        embed.add_field(name=f"Up Next ({len(queue)})", value="\n".join(queue_lines), inline=False)
    return embed


def create_error_embed(message: str) -> discord.Embed:
    """에러 Embed (레거시)"""
    return discord.Embed(title="Error", description=message, color=COLOR_STOPPED)
