"""Панель временной закрытой голосовой комнаты."""

import logging

import discord
from discord import app_commands

from services.voice_rooms import EMPTY_ROOM_GRACE_MS, RoomError
from utils.decorators import slash_command_check

logger = logging.getLogger(__name__)
NO_MENTIONS = discord.AllowedMentions.none()
TARGET_ACTIONS = {
    "grant": ("Кому дать доступ", "Доступ выдан"),
    "revoke": ("У кого отозвать доступ", "Доступ отозван"),
    "eject": ("Кого отключить", "Участник отключён"),
}


async def _show_error(interaction: discord.Interaction, error: Exception) -> None:
    if isinstance(error, RoomError):
        message = str(error)
    elif isinstance(error, discord.Forbidden):
        message = "У бота недостаточно прав для этого действия в Discord."
    elif isinstance(error, discord.NotFound):
        message = "Комната или участник уже недоступны."
    else:
        logger.error("Ошибка управления временной комнатой", exc_info=error)
        message = "Не удалось выполнить действие. Попробуйте ещё раз."
    if interaction.response.is_done():
        await interaction.edit_original_response(content=message, view=None)
    else:
        await interaction.response.send_message(message, ephemeral=True)


class _RoomTargets(discord.ui.View):
    def __init__(self, channel_id: int, action: str):
        super().__init__(timeout=300)
        self.channel_id = channel_id
        self.action = action
        self.member.placeholder = TARGET_ACTIONS[action][0]

    @discord.ui.select(cls=discord.ui.UserSelect)
    async def member(self, interaction: discord.Interaction, select: discord.ui.UserSelect):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            target = select.values[0]
            if not isinstance(target, discord.Member):
                target = await interaction.guild.fetch_member(target.id)
            manager = interaction.client.voice_room_manager
            if self.action == "eject":
                await manager.eject(interaction.user, self.channel_id, target)
            else:
                await manager.change_access(interaction.user, self.channel_id, target, grant=self.action == "grant")
        except Exception as error:
            await _show_error(interaction, error)
            return
        await interaction.edit_original_response(
            content=f"{TARGET_ACTIONS[self.action][1]} · {target.mention}",
            allowed_mentions=NO_MENTIONS,
        )


class _RoomSettings(discord.ui.Modal, title="Настройки комнаты"):
    name = discord.ui.TextInput(label="Название", max_length=100)
    limit = discord.ui.TextInput(label="Количество мест · 0 без ограничения", max_length=2)

    def __init__(self, channel: discord.VoiceChannel):
        super().__init__(timeout=300)
        self.channel_id = channel.id
        self.name.default = channel.name
        self.limit.default = str(channel.user_limit)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        name, limit = self.name.value.strip(), self.limit.value.strip()
        if not name or not limit.isascii() or not limit.isdecimal() or not 0 <= int(limit) <= 99:
            await interaction.response.send_message("Укажите название и число мест от 0 до 99.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await interaction.client.voice_room_manager.edit(interaction.user, self.channel_id, name, int(limit))
        except Exception as error:
            await _show_error(interaction, error)
            return
        await interaction.edit_original_response(content="Настройки сохранены.")


class _RoomControls(discord.ui.View):
    def __init__(self, channel_id: int):
        super().__init__(timeout=900)
        self.channel_id = channel_id

    async def _target(self, interaction: discord.Interaction, action: str) -> None:
        await interaction.response.send_message(TARGET_ACTIONS[action][0], view=_RoomTargets(self.channel_id, action), ephemeral=True)

    @discord.ui.button(label="Добавить доступ", style=discord.ButtonStyle.primary, row=0)
    async def grant(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._target(interaction, "grant")

    @discord.ui.button(label="Отозвать доступ", row=0)
    async def revoke(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._target(interaction, "revoke")

    @discord.ui.button(label="Выгнать", row=0)
    async def eject(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._target(interaction, "eject")

    @discord.ui.button(label="Настройки", row=1)
    async def settings(self, interaction: discord.Interaction, button: discord.ui.Button):
        try:
            channel = await interaction.client.voice_room_manager.controls(interaction.user, self.channel_id)
        except Exception as error:
            await _show_error(interaction, error)
            return
        await interaction.response.send_modal(_RoomSettings(channel))

    @discord.ui.button(label="Закрыть комнату", style=discord.ButtonStyle.danger, row=1)
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        try:
            await interaction.client.voice_room_manager.close(interaction.user, self.channel_id)
        except Exception as error:
            await interaction.followup.send(str(error) if isinstance(error, RoomError) else "Не удалось закрыть комнату.", ephemeral=True)
            if not isinstance(error, RoomError):
                logger.error("Не удалось закрыть временную комнату", exc_info=error)
            return
        await interaction.edit_original_response(content="Комната закрыта.", view=None)


async def _show_room(
    interaction: discord.Interaction,
    *,
    name: str | None = None,
    channel: discord.VoiceChannel | None = None,
    guest: discord.Member | None = None,
) -> None:
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        managed = await interaction.client.voice_room_manager.open(
            interaction.user,
            (name or "").strip() or None,
            channel.id if channel else None,
            guest=guest,
        )
    except Exception as error:
        await _show_error(interaction, error)
        return
    content = f"{managed.mention} · закрытый доступ\nПустая комната удаляется через {EMPTY_ROOM_GRACE_MS // 60_000} мин."
    if guest is not None and guest.id != interaction.user.id:
        content += f"\n{guest.mention} может войти в комнату."
    await interaction.edit_original_response(content=content, view=_RoomControls(managed.id), allowed_mentions=NO_MENTIONS)


def setup_room_commands(bot):
    @bot.tree.command(name="room", description="Создать закрытую голосовую комнату или открыть её настройки")
    @app_commands.guild_only()
    @slash_command_check()
    @app_commands.describe(name="Название новой комнаты", channel="Существующая комната для управления")
    async def room(
        interaction: discord.Interaction,
        name: app_commands.Range[str, 1, 100] | None = None,
        channel: discord.VoiceChannel | None = None,
    ):
        await _show_room(interaction, name=name, channel=channel)

    @bot.tree.context_menu(name="Создать комнату")
    @app_commands.guild_only()
    @slash_command_check("room")
    async def room_menu(interaction: discord.Interaction, member: discord.Member):
        await _show_room(interaction, guest=member)
