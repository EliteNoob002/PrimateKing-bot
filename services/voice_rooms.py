"""Доступ и время жизни временных голосовых комнат."""

import asyncio
import logging
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from time import time_ns
from uuid import uuid4

import discord
from discord.ext import tasks
from sqlalchemy import select

from models.voice_room import VoiceRoom, VoiceRoomEvent
from utils.database import get_session

logger = logging.getLogger(__name__)
EMPTY_ROOM_GRACE_MS = 5 * 60 * 1000


class RoomError(Exception):
    """Сообщение об ожидаемой ошибке, которое можно показать пользователю."""


@dataclass(frozen=True)
class Room:
    channel_id: int
    guild_id: int
    owner_id: int
    empty_until_ms: int | None


@dataclass(frozen=True)
class _PendingRoom:
    event_id: str
    guild_id: int
    owner_id: int
    requested_ms: int


def _now_ms() -> int:
    return time_ns() // 1_000_000


def _room_record(row: VoiceRoom) -> Room:
    return Room(row.channel_id, row.guild_id, row.owner_id, row.empty_until_ms)


def _read_room(channel_id: int) -> Room | None:
    with get_session() as session:
        row = session.get(VoiceRoom, channel_id)
        return _room_record(row) if row else None


def _read_rooms(guild_ids: list[int], owner_id: int | None = None) -> list[Room]:
    query = select(VoiceRoom).where(VoiceRoom.guild_id.in_(guild_ids))
    if owner_id is not None:
        query = query.where(VoiceRoom.owner_id == owner_id)
    with get_session() as session:
        return [_room_record(row) for row in session.scalars(query.order_by(VoiceRoom.channel_id.desc()))]


def _channel_created_ms(channel_id: int) -> int:
    return round(discord.utils.snowflake_time(channel_id).timestamp() * 1000)


def _event(
    guild_id: int,
    channel_id: int | None,
    action: str,
    *,
    actor_id: int | None = None,
    target_id: int | None = None,
    details: dict | None = None,
    occurred_ms: int | None = None,
) -> VoiceRoomEvent:
    return VoiceRoomEvent(
        id=uuid4().hex,
        guild_id=guild_id,
        channel_id=channel_id,
        action=action,
        occurred_ms=_now_ms() if occurred_ms is None else occurred_ms,
        actor_id=actor_id,
        target_id=target_id,
        details=details or {},
    )


def _begin_creation(guild_id: int, owner_id: int, name: str, guest_id: int | None) -> str:
    event = _event(guild_id, None, "creating", actor_id=owner_id, target_id=guest_id, details={"name": name})
    event_id = event.id
    with get_session() as session:
        session.add(event)
    return event_id


def _read_pending_rooms(guild_ids: list[int], owner_id: int | None = None) -> list[_PendingRoom]:
    query = select(VoiceRoomEvent).where(VoiceRoomEvent.guild_id.in_(guild_ids), VoiceRoomEvent.action == "creating")
    if owner_id is not None:
        query = query.where(VoiceRoomEvent.actor_id == owner_id)
    with get_session() as session:
        return [
            _PendingRoom(event.id, event.guild_id, event.actor_id, event.occurred_ms)
            for event in session.scalars(query)
            if event.actor_id is not None
        ]


def _finish_creation(event_id: str, room: Room, details: dict) -> None:
    with get_session() as session:
        event = session.get(VoiceRoomEvent, event_id, with_for_update=True)
        if event.action != "creating":
            return
        event.channel_id = room.channel_id
        event.action = "created"
        event.occurred_ms = _channel_created_ms(room.channel_id)
        event.details = {**event.details, **details}
        if event.target_id is not None:
            session.add(
                _event(
                    room.guild_id,
                    room.channel_id,
                    "access_granted",
                    actor_id=room.owner_id,
                    target_id=event.target_id,
                    occurred_ms=event.occurred_ms,
                )
            )
            event.target_id = None
        session.add(VoiceRoom(**vars(room)))


def _finish_failed_creation(event_id: str, action: str) -> None:
    with get_session() as session:
        event = session.get(VoiceRoomEvent, event_id, with_for_update=True)
        if event.action == "creating":
            event.action = action


def _ensure_created_event(session, room: Room, details: dict | None = None) -> None:
    query = select(VoiceRoomEvent.id).where(VoiceRoomEvent.channel_id == room.channel_id, VoiceRoomEvent.action == "created").limit(1)
    if session.scalar(query) is None:
        session.add(
            _event(
                room.guild_id,
                room.channel_id,
                "created",
                actor_id=room.owner_id,
                occurred_ms=_channel_created_ms(room.channel_id),
                details=details,
            )
        )


def _record_room_action(
    room: Room,
    action: str,
    *,
    actor_id: int | None = None,
    target_id: int | None = None,
    details: dict | None = None,
    channel_details: dict | None = None,
) -> None:
    with get_session() as session:
        _ensure_created_event(session, room, channel_details)
        session.add(_event(room.guild_id, room.channel_id, action, actor_id=actor_id, target_id=target_id, details=details))


def _remember_existing_room(room: Room, details: dict) -> None:
    with get_session() as session:
        _ensure_created_event(session, room, details)


def _retire_room(channel_id: int, action: str, *, actor_id: int | None = None, details: dict | None = None) -> None:
    with get_session() as session:
        row = session.get(VoiceRoom, channel_id, with_for_update=True)
        if row:
            _ensure_created_event(session, _room_record(row), details)
            session.add(_event(row.guild_id, row.channel_id, action, actor_id=actor_id))
            session.delete(row)


def _channel_details(channel: discord.VoiceChannel) -> dict:
    return {"name": channel.name, "category_id": channel.category_id, "user_limit": channel.user_limit}


def _creation_reason(event_id: str) -> str:
    return f"Создание временной голосовой комнаты · {event_id}"


def _save_deadline(channel_id: int, deadline: int | None) -> None:
    with get_session() as session:
        row = session.get(VoiceRoom, channel_id)
        if row:
            row.empty_until_ms = deadline


async def _find_channel(guild: discord.Guild, channel_id: int):
    channel = guild.get_channel(channel_id)
    if channel is None:
        with suppress(discord.NotFound):
            channel = await guild.fetch_channel(channel_id)
    return channel


class VoiceRoomManager:
    def __init__(self, bot):
        self.bot = bot
        self._lock = asyncio.Lock()
        self._connected = False

    async def open(
        self,
        member: discord.Member,
        name: str | None,
        channel_id: int | None,
        *,
        guest: discord.Member | None = None,
    ) -> discord.VoiceChannel:
        guild = member.guild
        if guest is not None and guest.guild.id != guild.id:
            raise RoomError("Выберите участника этого сервера.")
        async with self._lock:
            channel = None
            owner_id = member.id
            if channel_id is not None:
                channel, room = await self._managed(member, channel_id)
                owner_id = room.owner_id
            else:
                pending_rooms = await asyncio.to_thread(_read_pending_rooms, [guild.id], member.id)
                for pending in pending_rooms:
                    if not await self._recover_creation(guild, pending):
                        raise RoomError("Предыдущий запрос на создание комнаты ещё проверяется. Попробуйте позже.")
                for room in await asyncio.to_thread(_read_rooms, [guild.id], member.id):
                    existing = await _find_channel(guild, room.channel_id)
                    if isinstance(existing, discord.VoiceChannel):
                        channel = existing
                        break
                    await asyncio.to_thread(_retire_room, room.channel_id, "missing")
            if guest is not None and (guest.id == owner_id or guest.guild_permissions.administrator):
                guest = None
            if channel is not None:
                if guest is not None:
                    await self._grant_access(channel, room, member, guest)
                return channel

            voice = member.voice
            category = voice.channel.category if voice and voice.channel else None
            overwrites = {
                guild.default_role: discord.PermissionOverwrite(view_channel=True, connect=False),
                member: discord.PermissionOverwrite(view_channel=True, connect=True),
            }
            if guest is not None:
                overwrites[guest] = discord.PermissionOverwrite(view_channel=True, connect=True)
            room_name = name or member.display_name[:100]
            event_id = await asyncio.to_thread(_begin_creation, guild.id, member.id, room_name, guest.id if guest else None)
            try:
                channel = await guild.create_voice_channel(
                    room_name, category=category, overwrites=overwrites, reason=_creation_reason(event_id)
                )
            except discord.HTTPException as error:
                if 400 <= error.status < 500 and error.status != 429:
                    await asyncio.to_thread(_finish_failed_creation, event_id, "creation_failed")
                raise
            room = Room(channel.id, guild.id, member.id, _now_ms() + EMPTY_ROOM_GRACE_MS)
            await asyncio.to_thread(_finish_creation, event_id, room, _channel_details(channel))
            return channel

    async def _recover_creation(self, guild: discord.Guild, pending: _PendingRoom) -> bool:
        # A channel can be created by Discord even if the process exits before storing its ID.
        after = datetime.fromtimestamp((pending.requested_ms - 60_000) / 1000, tz=timezone.utc)
        async for entry in guild.audit_logs(limit=None, user=self.bot.user, after=after, action=discord.AuditLogAction.channel_create):
            if entry.reason != _creation_reason(pending.event_id) or entry.target is None:
                continue
            channel_id = entry.target.id
            channel = await _find_channel(guild, channel_id)
            room = Room(channel_id, pending.guild_id, pending.owner_id, _now_ms() + EMPTY_ROOM_GRACE_MS)
            details = _channel_details(channel) if isinstance(channel, discord.VoiceChannel) else {}
            await asyncio.to_thread(_finish_creation, pending.event_id, room, details)
            if not isinstance(channel, discord.VoiceChannel):
                await asyncio.to_thread(_retire_room, channel_id, "missing")
            return True
        if pending.requested_ms + EMPTY_ROOM_GRACE_MS <= _now_ms():
            await asyncio.to_thread(_finish_failed_creation, pending.event_id, "creation_unconfirmed")
            return True
        return False

    async def _managed(self, actor: discord.Member, channel_id: int) -> tuple[discord.VoiceChannel, Room]:
        room = await asyncio.to_thread(_read_room, channel_id)
        if not room or room.guild_id != actor.guild.id:
            raise RoomError("Эта временная комната уже недоступна.")
        if room.owner_id != actor.id and not actor.guild_permissions.administrator:
            raise RoomError("Управлять комнатой могут её владелец и администраторы сервера.")
        channel = await _find_channel(actor.guild, channel_id)
        if not isinstance(channel, discord.VoiceChannel):
            raise RoomError("Эта временная комната уже недоступна.")
        return channel, room

    async def controls(self, actor: discord.Member, channel_id: int) -> discord.VoiceChannel:
        async with self._lock:
            channel, _ = await self._managed(actor, channel_id)
            return channel

    async def edit(self, actor: discord.Member, channel_id: int, name: str, user_limit: int) -> None:
        async with self._lock:
            channel, room = await self._managed(actor, channel_id)
            old = _channel_details(channel)
            updated = await channel.edit(name=name, user_limit=user_limit, reason=f"Настройки временной комнаты · {actor.id}")
            new = _channel_details(updated) if updated is not None else {**old, "name": name, "user_limit": user_limit}
            await asyncio.to_thread(
                _record_room_action,
                room,
                "updated",
                actor_id=actor.id,
                channel_details=old,
                details={"before": old, "after": new},
            )

    async def change_access(self, actor: discord.Member, channel_id: int, target: discord.Member, *, grant: bool) -> None:
        async with self._lock:
            channel, room = await self._managed(actor, channel_id)
            if target.guild.id != room.guild_id or target.id == room.owner_id or target.guild_permissions.administrator:
                raise RoomError("У владельца и администраторов есть постоянный доступ.")
            if grant:
                await self._grant_access(channel, room, actor, target)
            else:
                await channel.set_permissions(target, overwrite=None, reason=f"Отзыв доступа во временную комнату · {actor.id}")
                disconnected = False
                try:
                    if target.id in channel.voice_states:
                        await target.move_to(None, reason=f"Отозван доступ во временную комнату · {actor.id}")
                        disconnected = True
                finally:
                    await asyncio.to_thread(
                        _record_room_action,
                        room,
                        "access_revoked",
                        actor_id=actor.id,
                        target_id=target.id,
                        channel_details=_channel_details(channel),
                        details={"disconnected": disconnected},
                    )

    @staticmethod
    async def _grant_access(channel: discord.VoiceChannel, room: Room, actor: discord.Member, target: discord.Member) -> None:
        await channel.set_permissions(target, view_channel=True, connect=True, reason=f"Доступ во временную комнату · {actor.id}")
        await asyncio.to_thread(
            _record_room_action, room, "access_granted", actor_id=actor.id, target_id=target.id, channel_details=_channel_details(channel)
        )

    async def eject(self, actor: discord.Member, channel_id: int, target: discord.Member) -> None:
        async with self._lock:
            channel, room = await self._managed(actor, channel_id)
            if target.id == room.owner_id or (target.guild_permissions.administrator and not actor.guild_permissions.administrator):
                raise RoomError("Этого участника нельзя отключить из панели комнаты.")
            if target.guild.id != room.guild_id or target.id not in channel.voice_states:
                raise RoomError("Этот участник сейчас не в комнате.")
            await target.move_to(None, reason=f"Отключение из временной комнаты · {actor.id}")
            await asyncio.to_thread(
                _record_room_action,
                room,
                "member_ejected",
                actor_id=actor.id,
                target_id=target.id,
                channel_details=_channel_details(channel),
            )

    async def close(self, actor: discord.Member, channel_id: int) -> None:
        async with self._lock:
            channel, _ = await self._managed(actor, channel_id)
            await self._close_channel(channel, "closed", actor_id=actor.id)

    async def _close_channel(self, channel: discord.VoiceChannel, action: str, *, actor_id: int | None = None) -> None:
        reason = "Временная комната опустела" if actor_id is None else f"Закрытие временной комнаты · {actor_id}"
        try:
            await channel.delete(reason=reason)
        except discord.NotFound:
            action, actor_id = "missing", None
        await asyncio.to_thread(_retire_room, channel.id, action, actor_id=actor_id, details=_channel_details(channel))

    async def _room_activity(self, channel: discord.VoiceChannel, room: Room) -> None:
        if channel.voice_states:
            if room.empty_until_ms is not None:
                await asyncio.to_thread(_save_deadline, channel.id, None)
            return
        now = _now_ms()
        if room.empty_until_ms is None:
            await asyncio.to_thread(_save_deadline, channel.id, now + EMPTY_ROOM_GRACE_MS)
        elif self._connected and room.empty_until_ms <= now:
            await self._close_channel(channel, "expired")

    @tasks.loop(seconds=30)
    async def _cleanup(self):
        await self._reconcile_rooms()

    async def _reconcile_rooms(self, *, remember_existing: bool = False) -> None:
        try:
            async with self._lock:
                if not self._connected:
                    return
                guilds = {guild.id: guild for guild in self.bot.guilds if not guild.unavailable}
                if not guilds:
                    return
                for pending in await asyncio.to_thread(_read_pending_rooms, list(guilds)):
                    try:
                        await self._recover_creation(guilds[pending.guild_id], pending)
                    except Exception:
                        logger.exception("Не удалось восстановить создание временной комнаты %s", pending.event_id)
                for room in await asyncio.to_thread(_read_rooms, list(guilds)):
                    try:
                        channel = await _find_channel(guilds[room.guild_id], room.channel_id)
                        if isinstance(channel, discord.VoiceChannel):
                            if remember_existing:
                                await asyncio.to_thread(_remember_existing_room, room, _channel_details(channel))
                            await self._room_activity(channel, room)
                        else:
                            await asyncio.to_thread(_retire_room, room.channel_id, "missing")
                    except Exception:
                        logger.exception("Не удалось проверить временную комнату %s", room.channel_id)
        except Exception:
            logger.exception("Не удалось проверить временные комнаты")

    async def _on_ready(self) -> None:
        self._connected = True
        await self._reconcile_rooms(remember_existing=True)
        if not self._cleanup.is_running():
            self._cleanup.start()

    async def _on_disconnect(self) -> None:
        self._connected = False

    async def _on_voice_state(self, member, before, after) -> None:
        channels = (before.channel, after.channel)
        if channels[0] == channels[1]:
            return
        async with self._lock:
            for channel in channels:
                if isinstance(channel, discord.VoiceChannel):
                    room = await asyncio.to_thread(_read_room, channel.id)
                    if room:
                        await self._room_activity(channel, room)

    async def _on_channel_delete(self, channel) -> None:
        if isinstance(channel, discord.VoiceChannel):
            async with self._lock:
                await asyncio.to_thread(_retire_room, channel.id, "deleted_externally", details=_channel_details(channel))

    def register(self) -> None:
        self.bot.add_listener(self._on_ready, "on_ready")
        self.bot.add_listener(self._on_ready, "on_resumed")
        self.bot.add_listener(self._on_disconnect, "on_disconnect")
        self.bot.add_listener(self._on_voice_state, "on_voice_state_update")
        self.bot.add_listener(self._on_channel_delete, "on_guild_channel_delete")
