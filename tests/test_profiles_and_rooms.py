import asyncio
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest
from discord.components import _component_factory
from discord.ext import commands
from discord.ui.view import ViewStore
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from commands import profile as profile_commands
from commands.room import setup_room_commands
from models.command_setting import CommandSetting
from models.profile import ProfileTitle, VoiceSession
from models.user import User
from models.voice_room import VoiceRoom, VoiceRoomEvent
from services.api_sync import _rename_profile_settings
from services.profile import grant_title, read_profile, revoke_title, select_title
from services.voice_rooms import (
    EMPTY_ROOM_GRACE_MS,
    RoomError,
    VoiceRoomManager,
    _begin_creation,
    _creation_reason,
    _read_room,
)
from services.voice_stats import PROFILE_WINDOW_MS, VoiceStats, VoiceTracker, read_voice_stats
from utils import database


@pytest.fixture
def db(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'bot.db').as_posix()}")
    for model in (CommandSetting, User, VoiceSession, VoiceRoom, VoiceRoomEvent, ProfileTitle):
        model.__table__.create(engine)
    database.Base.metadata.tables["bot_profile_title_selections"].create(engine)
    monkeypatch.setattr(database, "_SessionLocal", sessionmaker(bind=engine, autoflush=False))
    yield database.get_session
    engine.dispose()


def test_shared_voice_counts_overlaps_and_clips_window(db, monkeypatch):
    now = PROFILE_WINDOW_MS * 2
    cutoff = now - PROFILE_WINDOW_MS
    monkeypatch.setattr("services.voice_stats._now_ms", lambda: now)

    def span(user, channel, start, end, guild=1):
        return VoiceSession(
            id=f"{guild}-{channel}-{user}-{start}",
            guild_id=guild,
            user_id=user,
            channel_id=channel,
            started_ms=cutoff + start,
            ended_ms=cutoff + end,
        )

    with db() as session:
        session.add_all(
            [
                span(1, 10, -5_000, 10_000),
                span(2, 10, -2_000, 8_000),
                span(3, 10, 4_000, 10_000),
                span(1, 11, 12_000, 20_000),
                span(2, 11, 13_000, 15_000),
                span(5, 12, 12_000, 20_000),
                span(6, 11, 12_000, 20_000, guild=2),
            ]
        )

    assert read_voice_stats(1, 1) == VoiceStats(12_000, [(2, 10_000), (3, 6_000)])
    assert read_voice_stats(1, 1, all_time=True) == VoiceStats(14_000, [(2, 12_000), (3, 6_000)])


def test_voice_tracker_counts_closed_channels_and_excludes_afk_and_disconnected_time(db, monkeypatch):
    clock = Mock(side_effect=range(1_000, 11_000, 1_000))
    monkeypatch.setattr("services.voice_stats._now_ms", clock)
    guild = SimpleNamespace(id=1, default_role=object())

    def voice_channel(channel_id, *, allows_connect=True):
        channel = Mock(spec=discord.VoiceChannel, id=channel_id)
        channel.permissions_for.return_value = discord.Permissions(view_channel=True, connect=allows_connect)
        return channel

    common = voice_channel(10)
    private = voice_channel(11, allows_connect=False)
    guild.afk_channel = voice_channel(12)
    alice = SimpleNamespace(id=1, guild=guild, bot=False)
    bob = SimpleNamespace(id=2, guild=guild, bot=False)
    tracker = VoiceTracker(Mock())
    tracker._connected = True

    async def simulate():
        async def change(member, before, after):
            await tracker._on_voice_state(member, SimpleNamespace(channel=before), SimpleNamespace(channel=after))

        await change(alice, None, common)
        await change(bob, None, common)
        await tracker.checkpoint()
        assert await asyncio.to_thread(read_voice_stats, 1, 1, all_time=True) == VoiceStats(1_000, [(2, 1_000)])
        await change(bob, common, private)
        await change(alice, common, private)
        await tracker.checkpoint()
        assert await asyncio.to_thread(read_voice_stats, 1, 1, all_time=True) == VoiceStats(3_000, [(2, 3_000)])
        await change(bob, private, guild.afk_channel)
        await change(alice, private, guild.afk_channel)
        await tracker.disconnect()
        await change(alice, guild.afk_channel, None)

    asyncio.run(simulate())
    assert read_voice_stats(1, 1, all_time=True) == VoiceStats(4_000, [(2, 4_000)])


def test_voice_details_buttons_and_discord_message_update(monkeypatch):
    partners = [(user_id, 60_000) for user_id in range(10, 20)]
    stats = Mock(return_value=VoiceStats(600_000, partners))
    monkeypatch.setattr(profile_commands, "read_voice_stats", stats)
    interaction = SimpleNamespace(
        client=SimpleNamespace(voice_tracker=SimpleNamespace(checkpoint=AsyncMock())),
        response=SimpleNamespace(defer=AsyncMock()),
        edit_original_response=AsyncMock(),
    )

    async def simulate():
        member = SimpleNamespace(id=1, display_name="Test", guild=SimpleNamespace(id=2))
        view = profile_commands._VoiceDetails(member)
        store = ViewStore(Mock())
        store.add_view(view, message_id=100)
        try:
            await view.period.callback(interaction)
            stats.assert_called_with(2, 1, all_time=True)
            assert view.period.label == "30 дней"
            await view.next.callback(interaction)
            components = view.to_components()
            remote_next = components[0]["components"][2]
            assert remote_next["disabled"]
            remote_next["disabled"] = False
            store.update_from_message(100, components)
            assert not view.next.disabled
            await view.previous.callback(interaction)
            assert "Страница 1 из 2" in interaction.edit_original_response.await_args.kwargs["content"]
        finally:
            view.stop()

    asyncio.run(simulate())


@pytest.mark.parametrize(("label", "expected"), [("Подробнее", "войс за 30 дней"), ("Титулы", "Титулы · Member")])
def test_profile_buttons_dispatch_after_restart(monkeypatch, label, expected):
    guild = SimpleNamespace(id=1, get_member=Mock(return_value=None), fetch_member=AsyncMock())
    member = SimpleNamespace(id=20, display_name="Member", joined_at=None, guild=guild)
    guild.fetch_member.return_value = member
    monkeypatch.setattr(profile_commands, "read_profile", Mock(return_value=(0, None)))
    monkeypatch.setattr(profile_commands, "read_voice_stats", Mock(return_value=VoiceStats(0, [])))
    monkeypatch.setattr(profile_commands, "read_titles", Mock(return_value=([], None)))
    monkeypatch.setattr(profile_commands, "_read_avatar", AsyncMock(return_value=None))
    monkeypatch.setattr(profile_commands, "render_profile_card", Mock(return_value=BytesIO(b"image")))
    interaction = SimpleNamespace(
        guild=guild,
        user=SimpleNamespace(id=21),
        client=SimpleNamespace(voice_tracker=SimpleNamespace(checkpoint=AsyncMock())),
        response=SimpleNamespace(defer=AsyncMock()),
        edit_original_response=AsyncMock(),
    )

    async def simulate():
        await profile_commands._show_profile(interaction, member)
        card = interaction.edit_original_response.await_args.kwargs
        assert card["view"].timeout is None
        interaction.message = SimpleNamespace(
            id=100,
            flags=discord.MessageFlags(),
            components=[_component_factory(row) for row in card["view"].to_components()],
        )
        card["attachments"][0].close()
        interaction.edit_original_response.reset_mock()
        interaction.response.defer.reset_mock()

        fresh_bot = commands.Bot(command_prefix="!", intents=discord.Intents.default())
        profile_commands.setup_profile_commands(fresh_bot)
        store = fresh_bot._connection._view_store
        tasks = []
        monkeypatch.setattr(store, "add_task", tasks.append)
        component = next(button for row in interaction.message.components for button in row.children if button.label == label)
        interaction.data = {"component_type": component.type.value, "custom_id": component.custom_id}
        store.dispatch_view(component.type.value, component.custom_id, interaction)
        assert len(tasks) == 1
        await tasks[0]
        interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        guild.fetch_member.assert_awaited_once_with(member.id)
        assert expected in interaction.edit_original_response.await_args.kwargs["content"]

    asyncio.run(simulate())


def test_title_set_selects_existing_title_and_rechecks_admin_permission(db, monkeypatch):
    bot = commands.Bot(command_prefix="!", intents=discord.Intents.default())
    profile_commands.setup_profile_commands(bot)
    command = bot.tree.get_command("title").get_command("set")
    guild = SimpleNamespace(id=1)
    member = SimpleNamespace(id=20, display_name="Member", guild=guild)
    first = grant_title(guild.id, member.id, 10, "First", "")
    grant_title(guild.id, member.id, 10, "Second", "")
    command_interaction = SimpleNamespace(
        guild=guild,
        client=bot,
        user=SimpleNamespace(id=10),
        permissions=discord.Permissions(administrator=True),
        response=SimpleNamespace(defer=AsyncMock()),
        edit_original_response=AsyncMock(),
    )

    async def simulate():
        assert await command._check_can_run(command_interaction)
        await command.callback(command_interaction, member)
        command_interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        view = command_interaction.edit_original_response.await_args.kwargs["view"]
        assert view.choose in view.children
        assert {option.label for option in view.choose.options} == {"First", "Second"}

        store = ViewStore(Mock())
        store.add_view(view, message_id=100)
        tasks = []
        monkeypatch.setattr(store, "add_task", tasks.append)
        interaction = SimpleNamespace(
            message=SimpleNamespace(id=100),
            user=command_interaction.user,
            permissions=discord.Permissions.none(),
            response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
            edit_original_response=AsyncMock(),
            data={"values": [str(first)]},
        )
        try:
            store.dispatch_view(view.choose.type.value, view.choose.custom_id, interaction)
            await tasks[-1]
            interaction.response.send_message.assert_awaited_once()
            interaction.response.defer.assert_not_awaited()
            assert read_profile(guild.id, member.id)[1] == "Second"

            interaction.permissions = discord.Permissions(administrator=True)
            store.dispatch_view(view.choose.type.value, view.choose.custom_id, interaction)
            await tasks[-1]
            assert read_profile(guild.id, member.id)[1] == "First"
            assert "на карточке" in interaction.edit_original_response.await_args.kwargs["content"]
        finally:
            view.stop()

    asyncio.run(simulate())


def test_profile_preserves_counter_and_scopes_titles(db):
    with db() as session:
        session.add(User(id=20, count=17, name="member", admin="0"))
    first = grant_title(1, 20, 10, "Первый титул", "")
    second = grant_title(1, 20, 10, "Второй титул", "Причина")
    assert read_profile(1, 20) == (17, "Второй титул")
    assert read_profile(2, 20) == (17, None)
    assert not select_title(1, 21, first)
    assert select_title(1, 20, first)
    assert not revoke_title(2, 20, first, 11)
    assert read_profile(1, 20) == (17, "Первый титул")
    assert revoke_title(1, 20, first, 11)
    assert not select_title(1, 20, first)
    assert read_profile(1, 20) == (17, "Второй титул")
    with db() as session:
        assert session.get(ProfileTitle, first).revoked_by == 11
        assert session.get(ProfileTitle, second).granted_by == 10


def test_profile_inherits_legacy_command_switch(db):
    with db() as session:
        session.add_all(
            [
                CommandSetting(guild_id=None, command_type="slash", command_name="count", enabled=False),
                CommandSetting(guild_id=1, command_type="slash", command_name="count", enabled=True),
                CommandSetting(guild_id=1, command_type="slash", command_name="profile", enabled=False),
            ]
        )
    with db() as session:
        _rename_profile_settings(session)
        settings = session.query(CommandSetting).filter_by(command_name="profile").all()
        assert {setting.guild_id: setting.enabled for setting in settings} == {None: False, 1: False}


def _voice_room(channel_id):
    channel = Mock(spec=discord.VoiceChannel, id=channel_id, mention=f"<#{channel_id}>", voice_states={}, category_id=None, user_limit=0)
    channel.name = "Test"
    return channel


def test_room_member_menu_grants_access_when_creating_or_reopening(db):
    guild = Mock(id=100, default_role=object())
    channel = _voice_room(500)
    guild.get_channel.return_value = channel
    guild.create_voice_channel = AsyncMock(return_value=channel)
    owner = Mock(id=20, guild=guild, voice=None, guild_permissions=discord.Permissions.none(), display_name="Owner")
    guest = Mock(id=21, guild=guild, guild_permissions=discord.Permissions.none(), mention="<@21>")
    second_guest = Mock(id=22, guild=guild, guild_permissions=discord.Permissions.none(), mention="<@22>")
    bot = commands.Bot(command_prefix="!", intents=discord.Intents.default())
    bot.voice_room_manager = VoiceRoomManager(bot)
    profile_commands.setup_profile_commands(bot)
    setup_room_commands(bot)
    menu_type = discord.AppCommandType.user
    assert bot.tree.get_command("Показать профиль", type=menu_type)
    menu = bot.tree.get_command("Создать комнату", type=menu_type)
    assert menu is not None
    interaction = SimpleNamespace(client=bot, user=owner, response=SimpleNamespace(defer=AsyncMock()), edit_original_response=AsyncMock())

    async def simulate():
        await menu.callback(interaction, guest)
        overwrites = guild.create_voice_channel.await_args.kwargs["overwrites"]
        assert overwrites[guild.default_role].connect is False
        assert overwrites[owner].connect is True
        assert overwrites[guest].connect is True
        channel.set_permissions.assert_not_awaited()
        assert guest.mention in interaction.edit_original_response.await_args.kwargs["content"]

        await menu.callback(interaction, second_guest)
        guild.create_voice_channel.assert_awaited_once()
        assert channel.set_permissions.await_args.args == (second_guest,)
        assert channel.set_permissions.await_args.kwargs["connect"] is True
        assert second_guest.mention in interaction.edit_original_response.await_args.kwargs["content"]
        assert interaction.edit_original_response.await_args.kwargs["allowed_mentions"].to_dict() == {"parse": []}

    asyncio.run(simulate())
    with db() as session:
        grants = session.query(VoiceRoomEvent).filter_by(channel_id=channel.id, action="access_granted")
        assert {(row.actor_id, row.target_id) for row in grants} == {(owner.id, guest.id), (owner.id, second_guest.id)}


def test_room_access_ejection_and_persisted_cleanup(db, monkeypatch):
    now = 1_000
    monkeypatch.setattr("services.voice_rooms._now_ms", lambda: now)
    guild = Mock(id=100, default_role=object(), unavailable=False)
    channel = _voice_room(500)
    guild.get_channel.return_value = channel
    guild.create_voice_channel = AsyncMock(return_value=channel)
    owner = Mock(id=20, guild=guild, voice=None, guild_permissions=discord.Permissions.none())
    guest = Mock(id=21, guild=guild, guild_permissions=discord.Permissions.none(), move_to=AsyncMock())
    admin = Mock(id=22, guild=guild, guild_permissions=discord.Permissions(administrator=True))
    bot = SimpleNamespace(guilds=[guild])

    async def simulate():
        manager = VoiceRoomManager(bot)
        assert await manager.open(owner, "Test", None) is channel
        overwrites = guild.create_voice_channel.await_args.kwargs["overwrites"]
        assert overwrites[guild.default_role].view_channel is True
        assert overwrites[guild.default_role].connect is False
        assert overwrites[owner].connect is True

        manager = VoiceRoomManager(bot)
        assert await manager.open(admin, None, channel.id) is channel
        assert await manager.open(owner, None, None) is channel
        guild.create_voice_channel.assert_awaited_once()
        updated = _voice_room(channel.id)
        updated.name, updated.user_limit = "Updated", 8
        channel.edit.return_value = updated
        await manager.edit(owner, channel.id, "Updated", 8)
        with pytest.raises(RoomError):
            await manager.change_access(guest, channel.id, guest, grant=True)
        await manager.change_access(owner, channel.id, guest, grant=True)
        assert channel.set_permissions.await_args.kwargs["connect"] is True
        channel.voice_states[guest.id] = object()
        await manager.eject(owner, channel.id, guest)
        guest.move_to.assert_awaited_once()
        channel.set_permissions.assert_awaited_once()
        await manager.change_access(owner, channel.id, guest, grant=False)
        assert channel.set_permissions.await_args.kwargs["overwrite"] is None
        assert guest.move_to.await_count == 2

        manager._connected = True
        await manager._cleanup.coro(manager)
        assert _read_room(channel.id).empty_until_ms is None
        channel.voice_states.clear()
        await manager._cleanup.coro(manager)
        assert _read_room(channel.id).empty_until_ms == now + EMPTY_ROOM_GRACE_MS
        monkeypatch.setattr("services.voice_rooms._now_ms", lambda: now + EMPTY_ROOM_GRACE_MS)
        await manager._cleanup.coro(manager)
        channel.delete.assert_awaited_once()
        assert _read_room(channel.id) is None

    asyncio.run(simulate())
    with db() as session:
        events = {event.action: event for event in session.query(VoiceRoomEvent).filter_by(channel_id=channel.id)}
        assert set(events) == {"created", "updated", "access_granted", "member_ejected", "access_revoked", "expired"}
        assert events["created"].actor_id == owner.id
        assert events["created"].details["name"] == channel.name
        assert events["updated"].details["after"] == {"name": "Updated", "category_id": None, "user_limit": 8}
        assert events["member_ejected"].actor_id == owner.id
        assert events["member_ejected"].target_id == guest.id
        assert events["access_revoked"].details["disconnected"] is True
        assert events["expired"].actor_id is None


def test_room_startup_restores_interrupted_creation_and_reconciles_old_deadlines(db, monkeypatch):
    now = 1_800_000_000_000
    monkeypatch.setattr("services.voice_rooms._now_ms", lambda: now)
    guild = Mock(id=100, unavailable=False)
    user = Mock(id=13)
    expired, occupied, newly_empty, interrupted = [_voice_room(channel_id) for channel_id in range(500, 504)]
    occupied.voice_states[42] = object()
    channels = {channel.id: channel for channel in (expired, occupied, newly_empty, interrupted)}
    guild.get_channel.side_effect = channels.get
    event_id = _begin_creation(guild.id, 23, interrupted.name, 52)

    async def audit_logs(**kwargs):
        assert kwargs["user"] is user
        assert kwargs["action"] is discord.AuditLogAction.channel_create
        yield SimpleNamespace(reason="Другой канал", target=SimpleNamespace(id=777))
        yield SimpleNamespace(reason=_creation_reason(event_id), target=interrupted)

    guild.audit_logs = audit_logs
    with db() as session:
        session.add_all(
            [
                VoiceRoom(channel_id=expired.id, guild_id=guild.id, owner_id=20, empty_until_ms=now - 1),
                VoiceRoom(channel_id=occupied.id, guild_id=guild.id, owner_id=21, empty_until_ms=now - 1),
                VoiceRoom(channel_id=newly_empty.id, guild_id=guild.id, owner_id=22),
            ]
        )

    async def simulate():
        manager = VoiceRoomManager(SimpleNamespace(guilds=[guild], user=user))
        monkeypatch.setattr(manager._cleanup, "start", Mock())
        await manager._on_ready()
        assert _read_room(expired.id) is None
        expired.delete.assert_awaited_once()
        assert _read_room(occupied.id).empty_until_ms is None
        occupied.delete.assert_not_awaited()
        assert _read_room(newly_empty.id).empty_until_ms == now + EMPTY_ROOM_GRACE_MS
        assert _read_room(interrupted.id).owner_id == 23
        assert _read_room(interrupted.id).empty_until_ms == now + EMPTY_ROOM_GRACE_MS
        await manager._reconcile_rooms()

    asyncio.run(simulate())
    with db() as session:
        created = session.get(VoiceRoomEvent, event_id)
        assert (created.channel_id, created.action, created.actor_id) == (interrupted.id, "created", 23)
        grant = session.query(VoiceRoomEvent).filter_by(channel_id=interrupted.id, action="access_granted").one()
        assert grant.target_id == 52
        session.query(VoiceRoomEvent).filter_by(channel_id=expired.id, action="created").one()
        session.query(VoiceRoomEvent).filter_by(channel_id=expired.id, action="expired").one()
