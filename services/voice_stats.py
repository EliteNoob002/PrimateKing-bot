"""Учёт совместного времени в голосовых каналах."""

import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass
from time import time_ns
from uuid import uuid4

import discord
from discord.ext import tasks
from sqlalchemy import and_, select
from sqlalchemy.orm import aliased

from models.profile import VoiceSession
from utils.database import get_session

logger = logging.getLogger(__name__)
PROFILE_WINDOW_MS = 30 * 24 * 60 * 60 * 1000


@dataclass(frozen=True)
class VoiceStats:
    total_ms: int
    partners: list[tuple[int, int]]


@dataclass(frozen=True)
class _Span:
    id: str
    guild_id: int
    user_id: int
    channel_id: int
    started_ms: int


def _now_ms() -> int:
    return time_ns() // 1_000_000


def _tracked_voice_channel(channel, guild) -> bool:
    return isinstance(channel, discord.VoiceChannel) and channel != guild.afk_channel


def _save_spans(spans: list[tuple[_Span, int]]) -> None:
    with get_session() as session:
        existing = {
            entry.id: entry for entry in session.scalars(select(VoiceSession).where(VoiceSession.id.in_([span.id for span, _ in spans])))
        }
        for span, ended_ms in spans:
            if span.id in existing:
                existing[span.id].ended_ms = max(existing[span.id].ended_ms, ended_ms)
            else:
                session.add(
                    VoiceSession(
                        id=span.id,
                        guild_id=span.guild_id,
                        user_id=span.user_id,
                        channel_id=span.channel_id,
                        started_ms=span.started_ms,
                        ended_ms=ended_ms,
                    )
                )


def _union_duration(intervals: list[tuple[int, int]]) -> int:
    total = end = 0
    for start, stop in sorted(intervals):
        total += max(0, stop - max(start, end))
        end = max(end, stop)
    return total


def read_voice_stats(guild_id: int, user_id: int, *, all_time: bool = False) -> VoiceStats:
    peer = aliased(VoiceSession)
    cutoff = 0 if all_time else _now_ms() - PROFILE_WINDOW_MS
    query = (
        select(VoiceSession.started_ms, VoiceSession.ended_ms, peer.user_id, peer.started_ms, peer.ended_ms)
        .join(
            peer,
            and_(
                peer.guild_id == VoiceSession.guild_id,
                peer.channel_id == VoiceSession.channel_id,
                peer.user_id != VoiceSession.user_id,
                peer.started_ms < VoiceSession.ended_ms,
                peer.ended_ms > VoiceSession.started_ms,
                peer.ended_ms > cutoff,
            ),
        )
        .where(VoiceSession.guild_id == guild_id, VoiceSession.user_id == user_id, VoiceSession.ended_ms > cutoff)
    )
    overlaps = defaultdict(list)
    with get_session() as session:
        for start, end, peer_id, peer_start, peer_end in session.execute(query):
            overlap = (max(start, peer_start, cutoff), min(end, peer_end))
            if overlap[0] < overlap[1]:
                overlaps[peer_id].append(overlap)
    partners = sorted(
        ((peer_id, _union_duration(intervals)) for peer_id, intervals in overlaps.items()),
        key=lambda pair: (-pair[1], pair[0]),
    )
    return VoiceStats(_union_duration([interval for periods in overlaps.values() for interval in periods]), partners)


class VoiceTracker:
    def __init__(self, bot):
        self.bot = bot
        self._active: dict[tuple[int, int], _Span] = {}
        self._pending: dict[str, tuple[_Span, int]] = {}
        self._lock = asyncio.Lock()
        self._connected = False

    def _update(self, guild_id: int, user_id: int, channel_id: int | None, now: int) -> None:
        key = (guild_id, user_id)
        previous = self._active.get(key)
        if previous is not None:
            if previous.channel_id == channel_id:
                return
            del self._active[key]
            if now > previous.started_ms:
                self._pending[previous.id] = (previous, now)
        if channel_id is not None:
            self._active[key] = _Span(uuid4().hex, guild_id, user_id, channel_id, now)

    async def _flush(self, now: int, *, include_active: bool = False) -> None:
        spans = list(self._pending.values())
        if include_active:
            spans.extend((span, now) for span in self._active.values() if now > span.started_ms)
        if spans:
            try:
                await asyncio.to_thread(_save_spans, spans)
            except Exception:
                logger.exception("Не удалось сохранить голосовые сессии")
            else:
                self._pending.clear()

    async def checkpoint(self) -> None:
        async with self._lock:
            await self._flush(_now_ms(), include_active=self._connected)

    @tasks.loop(seconds=60)
    async def _periodic_checkpoint(self):
        await self.checkpoint()

    async def _on_ready(self) -> None:
        async with self._lock:
            self._connected = True
            now = _now_ms()
            available = {guild.id for guild in self.bot.guilds if not guild.unavailable}
            for guild in self.bot.guilds:
                if guild.id in available:
                    self._reconcile_guild(guild, now)
            for guild_id, user_id in list(self._active):
                if guild_id not in available:
                    self._update(guild_id, user_id, None, now)
            await self._flush(now)
        if not self._periodic_checkpoint.is_running():
            self._periodic_checkpoint.start()

    async def disconnect(self) -> None:
        now = _now_ms()
        async with self._lock:
            self._connected = False
            for guild_id, user_id in list(self._active):
                self._update(guild_id, user_id, None, now)
            await self._flush(now)

    async def _on_voice_state(self, member, before, after) -> None:
        before_channel, after_channel = before.channel, after.channel
        if before_channel == after_channel or member.bot:
            return
        now = _now_ms()
        async with self._lock:
            if self._connected:
                channel_id = after_channel.id if _tracked_voice_channel(after_channel, member.guild) else None
                self._update(member.guild.id, member.id, channel_id, now)
                await self._flush(now)

    def _reconcile_guild(self, guild, now: int) -> None:
        current = {
            member.id: channel.id
            for channel in guild.voice_channels
            if _tracked_voice_channel(channel, guild)
            for member in channel.members
            if not member.bot
        }
        tracked = {user_id for guild_id, user_id in self._active if guild_id == guild.id}
        for user_id in tracked | current.keys():
            self._update(guild.id, user_id, current.get(user_id), now)

    async def _update_guild(self, guild) -> None:
        now = _now_ms()
        async with self._lock:
            if self._connected:
                self._reconcile_guild(guild, now)
                await self._flush(now)

    async def _remove_guild(self, guild) -> None:
        now = _now_ms()
        async with self._lock:
            for guild_id, user_id in list(self._active):
                if guild_id == guild.id:
                    self._update(guild_id, user_id, None, now)
            await self._flush(now)

    async def _on_guild_update(self, before, after) -> None:
        if before.afk_channel != after.afk_channel:
            await self._update_guild(after)

    async def _on_channel_delete(self, channel) -> None:
        if isinstance(channel, discord.VoiceChannel):
            await self._update_guild(channel.guild)

    def register(self) -> None:
        self.bot.add_listener(self._on_ready, "on_ready")
        self.bot.add_listener(self._on_ready, "on_resumed")
        self.bot.add_listener(self.disconnect, "on_disconnect")
        self.bot.add_listener(self._on_voice_state, "on_voice_state_update")
        self.bot.add_listener(self._update_guild, "on_guild_join")
        self.bot.add_listener(self._update_guild, "on_guild_available")
        self.bot.add_listener(self._remove_guild, "on_guild_remove")
        self.bot.add_listener(self._remove_guild, "on_guild_unavailable")
        self.bot.add_listener(self._on_guild_update, "on_guild_update")
        self.bot.add_listener(self._on_channel_delete, "on_guild_channel_delete")
