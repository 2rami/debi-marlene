"""
서버 통계 수집 Cog

멤버 수, 메시지 수, 활동 로그를 수집하여 저장합니다.
"""

import asyncio

import discord
from discord.ext import commands, tasks
from datetime import datetime, timedelta, timezone
import logging
from collections import defaultdict

from run.core import store

KST = timezone(timedelta(hours=9))

logger = logging.getLogger(__name__)


def _persist_stats(counts, logs, guild_sizes):
    cutoff = (datetime.now(KST).date() - timedelta(days=30)).isoformat()
    # Read the current guild document inside the write transaction so a dashboard setting is never rolled back.
    with store.write_txn() as conn:
        for gid in counts.keys() | logs.keys():
            raw = store.get_raw(conn, 'guilds', gid)
            if raw is None:
                continue
            guild = store.decode(raw)
            if guild.get('STATUS') == '삭제됨' or guild.get('상태') == '삭제됨':
                continue
            stats = guild.setdefault('stats', {})
            daily = stats.setdefault('daily', {})
            members = stats.setdefault('members', {})
            for day, user_counts in sorted(counts.get(gid, {}).items()):
                entry = daily.setdefault(day, {'messages': 0, 'member_count': guild_sizes.get(gid, 0), 'active_users': 0})
                entry['messages'] += sum(count for count, _ in user_counts.values())
                for uid, (count, name) in user_counts.items():
                    member = members.setdefault(uid, {'messages': 0, 'name': ''})
                    member['messages'] += count
                    member['name'] = name
                    if member.get('last_active_date') != day:
                        entry['active_users'] += 1
                        member['last_active_date'] = day
            stats['daily'] = {day: value for day, value in daily.items() if day >= cutoff}
            stats['logs'] = (stats.get('logs', []) + logs.get(gid, []))[-1000:]
            store.put_raw(conn, 'guilds', gid, store.encode(guild))


class StatsCog(commands.Cog):
    """서버 통계 수집 Cog"""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.message_counts = defaultdict(lambda: defaultdict(dict))
        self.member_logs = defaultdict(list)

    async def cog_load(self):
        self.save_stats_task.start()

    def cog_unload(self):
        self.save_stats_task.cancel()

    @tasks.loop(minutes=5)
    async def save_stats_task(self):
        await self._flush_stats()

    @save_stats_task.before_loop
    async def before_save_stats(self):
        await self.bot.wait_until_ready()

    async def _flush_stats(self):
        if not self.message_counts and not self.member_logs:
            return
        counts, self.message_counts = self.message_counts, defaultdict(lambda: defaultdict(dict))
        logs, self.member_logs = self.member_logs, defaultdict(list)
        guild_sizes = {str(g.id): g.member_count or 0 for g in self.bot.guilds}
        try:
            await asyncio.to_thread(_persist_stats, counts, logs, guild_sizes)
        except Exception:
            # During the write the gateway keeps accepting messages; merge rather than clear them.
            for gid, days in counts.items():
                for day, members in days.items():
                    target = self.message_counts[gid][day]
                    for uid, (count, name) in members.items():
                        new_count, new_name = target.get(uid, (0, name))
                        target[uid] = (count + new_count, new_name)
            for gid, entries in logs.items():
                self.member_logs[gid][:0] = entries
            logger.exception("[Stats] 통계 저장 실패")

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return
        day = datetime.now(KST).date().isoformat()
        members = self.message_counts[str(message.guild.id)][day]
        uid = str(message.author.id)
        count, _ = members.get(uid, (0, ""))
        members[uid] = (count + 1, message.author.display_name)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        """멤버 입장 로그"""
        if member.bot:
            return

        guild_id = str(member.guild.id)
        self.member_logs[guild_id].append({
            'type': 'join',
            'user_id': str(member.id),
            'user_name': member.display_name,
            'timestamp': datetime.now().isoformat()
        })

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        """멤버 퇴장 로그"""
        if member.bot:
            return

        guild_id = str(member.guild.id)
        self.member_logs[guild_id].append({
            'type': 'leave',
            'user_id': str(member.id),
            'user_name': member.display_name,
            'timestamp': datetime.now().isoformat()
        })

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        """역할 변경 로그"""
        if before.bot:
            return

        # 역할 변경 감지
        added_roles = set(after.roles) - set(before.roles)
        removed_roles = set(before.roles) - set(after.roles)

        if not added_roles and not removed_roles:
            return

        guild_id = str(after.guild.id)

        if added_roles:
            self.member_logs[guild_id].append({
                'type': 'role_add',
                'user_id': str(after.id),
                'user_name': after.display_name,
                'roles': [r.name for r in added_roles],
                'timestamp': datetime.now().isoformat()
            })

        if removed_roles:
            self.member_logs[guild_id].append({
                'type': 'role_remove',
                'user_id': str(after.id),
                'user_name': after.display_name,
                'roles': [r.name for r in removed_roles],
                'timestamp': datetime.now().isoformat()
            })

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message):
        """메시지 삭제 로그"""
        if not message.guild or message.author.bot:
            return

        guild_id = str(message.guild.id)
        self.member_logs[guild_id].append({
            'type': 'message_delete',
            'user_id': str(message.author.id),
            'user_name': message.author.display_name,
            'channel': message.channel.name,
            'timestamp': datetime.now().isoformat()
        })

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message):
        """메시지 수정 로그"""
        if not after.guild or after.author.bot:
            return

        if before.content == after.content:
            return

        guild_id = str(after.guild.id)
        self.member_logs[guild_id].append({
            'type': 'message_edit',
            'user_id': str(after.author.id),
            'user_name': after.author.display_name,
            'channel': after.channel.name,
            'timestamp': datetime.now().isoformat()
        })


async def setup(bot: commands.Bot):
    await bot.add_cog(StatsCog(bot))

# cog 인스턴스가 만들어지기 전에 걸어야 복제본까지 핸들러가 따라간다.
from run.utils.task_guard import attach as _guard_task  # noqa: E402
_guard_task(StatsCog.save_stats_task, "통계 저장")
