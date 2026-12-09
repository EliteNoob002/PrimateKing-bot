"""PNG-профиль участника и ручная выдача титулов."""

import asyncio
from contextlib import suppress

import discord
from discord import app_commands

from services.profile import grant_title, read_profile, read_titles, revoke_title, select_title
from services.voice_stats import read_voice_stats
from ui.profile_card import CardPeer, format_duration, render_profile_card
from utils.decorators import slash_command_check

NO_MENTIONS = discord.AllowedMentions.none()
PAGE_SIZE = 8
TITLE_PAGE_SIZE = 4


async def _read_avatar(member: discord.Member | None, size: int) -> bytes | None:
    if member is None:
        return None
    try:
        return await asyncio.wait_for(member.display_avatar.replace(size=size, format="png").read(), timeout=5)
    except (discord.DiscordException, OSError, TimeoutError):
        return None


async def _card_peer(guild: discord.Guild, user_id: int, duration_ms: int) -> CardPeer:
    member = guild.get_member(user_id)
    if member is None:
        with suppress(discord.DiscordException, OSError, TimeoutError):
            member = await asyncio.wait_for(guild.fetch_member(user_id), timeout=5)
    return CardPeer(member.display_name if member else "Участник сервера", duration_ms, await _read_avatar(member, 64))


class _VoiceDetails(discord.ui.View):
    def __init__(self, member: discord.Member):
        super().__init__(timeout=300)
        self.member = member
        self.all_time = False
        self.page = 0

    async def content(self, interaction: discord.Interaction) -> str:
        await interaction.client.voice_tracker.checkpoint()
        stats = await asyncio.to_thread(read_voice_stats, self.member.guild.id, self.member.id, all_time=self.all_time)
        last_page = max(0, (len(stats.partners) - 1) // PAGE_SIZE)
        self.page = min(self.page, last_page)
        self.previous.disabled = self.page == 0
        self.next.disabled = self.page == last_page
        self.period.label = "30 дней" if self.all_time else "Всё время"
        window = "за всё время" if self.all_time else "за 30 дней"
        title = f"**{discord.utils.escape_markdown(self.member.display_name)} · войс {window}**"
        if not stats.partners:
            return f"{title}\nСовместных сессий за этот период пока нет."
        start = self.page * PAGE_SIZE
        rows = [f"<@{user_id}> · {format_duration(duration_ms)}" for user_id, duration_ms in stats.partners[start : start + PAGE_SIZE]]
        if last_page:
            rows.append(f"\nСтраница {self.page + 1} из {last_page + 1}")
        return "\n".join([title, f"Время в войсе с другими участниками · {format_duration(stats.total_ms)}\n", *rows])

    async def _update_details_message(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        await interaction.edit_original_response(content=await self.content(interaction), view=self, allowed_mentions=NO_MENTIONS)

    @discord.ui.button(label="Всё время", style=discord.ButtonStyle.primary)
    async def period(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.all_time = not self.all_time
        self.page = 0
        await self._update_details_message(interaction)

    @discord.ui.button(label="Назад")
    async def previous(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page = max(0, self.page - 1)
        await self._update_details_message(interaction)

    @discord.ui.button(label="Далее")
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page += 1
        await self._update_details_message(interaction)


class _TitleList(discord.ui.View):
    def __init__(self, member: discord.Member, viewer_id: int, *, admin_selection: bool = False):
        super().__init__(timeout=300)
        self.member = member
        self.viewer_id = viewer_id
        self.admin_selection = admin_selection
        self.page = 0
        if viewer_id != member.id and not admin_selection:
            self.remove_item(self.choose)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.viewer_id:
            await interaction.response.send_message("Это меню открыто для другого участника.", ephemeral=True)
            return False
        if self.admin_selection and not interaction.permissions.administrator:
            await interaction.response.send_message("Для выбора титула нужны права администратора.", ephemeral=True)
            return False
        return True

    async def content(self) -> str:
        titles, selected_id = await asyncio.to_thread(read_titles, self.member.guild.id, self.member.id)
        last_page = max(0, (len(titles) - 1) // TITLE_PAGE_SIZE)
        self.page = min(self.page, last_page)
        self.previous.disabled = self.page == 0
        self.next.disabled = self.page == last_page
        start = self.page * TITLE_PAGE_SIZE
        visible = titles[start : start + TITLE_PAGE_SIZE]
        self.choose.disabled = not visible
        self.choose.options = [
            discord.SelectOption(label=title.title, value=str(title.id), default=title.id == selected_id) for title in visible
        ] or [discord.SelectOption(label="Нет титулов", value="none")]
        rows = []
        for title in visible:
            name = discord.utils.escape_markdown(title.title)
            suffix = " · на карточке" if title.id == selected_id else ""
            reason = f" — {discord.utils.escape_markdown(title.reason)}" if title.reason else ""
            rows.append(f"**{name}**{suffix}{reason}")
        if last_page:
            rows.append(f"\nСтраница {self.page + 1} из {last_page + 1}")
        header = f"**Титулы · {discord.utils.escape_markdown(self.member.display_name)}**"
        return "\n".join([header, *(rows or ["Выданных титулов пока нет."])])

    async def edit(self, interaction: discord.Interaction) -> None:
        await interaction.edit_original_response(content=await self.content(), view=self, allowed_mentions=NO_MENTIONS)

    @discord.ui.select(placeholder="Титул для карточки", row=0)
    async def choose(self, interaction: discord.Interaction, select: discord.ui.Select):
        if not select.values or not select.values[0].isdigit():
            return await interaction.response.send_message("Этот титул уже недоступен.", ephemeral=True)
        await interaction.response.defer()
        if not await asyncio.to_thread(select_title, self.member.guild.id, self.member.id, int(select.values[0])):
            await interaction.followup.send("Этот титул уже недоступен.", ephemeral=True)
        await self.edit(interaction)

    @discord.ui.button(label="Назад", row=1)
    async def previous(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page = max(0, self.page - 1)
        await interaction.response.defer()
        await self.edit(interaction)

    @discord.ui.button(label="Далее", row=1)
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page += 1
        await interaction.response.defer()
        await self.edit(interaction)


class _ProfileAction(
    discord.ui.DynamicItem[discord.ui.Button], template=r"primate:profile:(?P<action>details|titles):(?P<member_id>[0-9]{1,20})",
):
    def __init__(self, action: str, member_id: int):
        self.action = action
        self.member_id = member_id
        super().__init__(
            discord.ui.Button(
                label="Подробнее" if action == "details" else "Титулы",
                custom_id=f"primate:profile:{action}:{member_id}",
            )
        )

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(match["action"], int(match["member_id"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        if guild is None:
            await interaction.edit_original_response(content="Карточка доступна только на сервере.")
            return

        member = guild.get_member(self.member_id)
        if member is None:
            try:
                member = await guild.fetch_member(self.member_id)
            except discord.NotFound:
                await interaction.edit_original_response(content="Участник больше не на сервере.")
                return
            except discord.HTTPException:
                await interaction.edit_original_response(content="Не удалось загрузить участника. Попробуйте ещё раз.")
                return

        if self.action == "details":
            view = _VoiceDetails(member)
            content = await view.content(interaction)
        else:
            view = _TitleList(member, interaction.user.id)
            content = await view.content()
        await interaction.edit_original_response(content=content, view=view, allowed_mentions=NO_MENTIONS)


async def _load_voice_stats(interaction: discord.Interaction, member: discord.Member):
    await interaction.client.voice_tracker.checkpoint()
    return await asyncio.to_thread(read_voice_stats, member.guild.id, member.id)


async def _show_profile(interaction: discord.Interaction, member: discord.Member) -> None:
    await interaction.response.defer(thinking=True)
    (count, title), stats, avatar = await asyncio.gather(
        asyncio.to_thread(read_profile, member.guild.id, member.id),
        _load_voice_stats(interaction, member),
        _read_avatar(member, 256),
    )
    peers = await asyncio.gather(*(_card_peer(member.guild, user_id, duration_ms) for user_id, duration_ms in stats.partners[:3]))
    joined = member.joined_at.strftime("%d.%m.%Y") if member.joined_at else None
    image = await asyncio.to_thread(render_profile_card, member.display_name, title, joined, avatar, stats.total_ms, count, peers)
    description = f"Профиль {member.display_name}. Время в войсе за 30 дней: {format_duration(stats.total_ms)}. Послали: {count}."
    if title:
        description += f" Титул: {title}."
    view = discord.ui.View(timeout=None)
    view.add_item(_ProfileAction("details", member.id))
    view.add_item(_ProfileAction("titles", member.id))
    await interaction.edit_original_response(
        attachments=[discord.File(image, filename="profile.png", description=description)],
        view=view,
        allowed_mentions=NO_MENTIONS,
    )


def setup_profile_commands(bot):
    bot.add_dynamic_items(_ProfileAction)

    @bot.tree.command(name="profile", description="Показать карточку участника сервера")
    @app_commands.guild_only()
    @slash_command_check()
    @app_commands.describe(member="Чей профиль показать. По умолчанию — ваш")
    async def profile(interaction: discord.Interaction, member: discord.Member | None = None):
        await _show_profile(interaction, member or interaction.user)

    @bot.tree.context_menu(name="Показать профиль")
    @app_commands.guild_only()
    @slash_command_check("profile")
    async def profile_menu(interaction: discord.Interaction, member: discord.Member):
        await _show_profile(interaction, member)

    titles = app_commands.Group(
        name="title",
        description="Управление титулами в профилях",
        guild_only=True,
        default_permissions=discord.Permissions(administrator=True),
    )

    @titles.command(name="set", description="Выбрать титул для карточки участника")
    @app_commands.checks.has_permissions(administrator=True)
    @slash_command_check("title set")
    @app_commands.describe(member="Чей титул выбрать")
    async def set_title(interaction: discord.Interaction, member: discord.Member):
        await interaction.response.defer(ephemeral=True, thinking=True)
        view = _TitleList(member, interaction.user.id, admin_selection=True)
        await view.edit(interaction)

    @titles.command(name="grant", description="Выдать участнику титул")
    @app_commands.checks.has_permissions(administrator=True)
    @slash_command_check("title grant")
    @app_commands.describe(member="Кому выдать титул", name="Титул", reason="За что выдан")
    async def grant(
        interaction: discord.Interaction,
        member: discord.Member,
        name: app_commands.Range[str, 1, 48],
        reason: app_commands.Range[str, 1, 150] | None = None,
    ):
        name = " ".join(name.split())
        if not name:
            return await interaction.response.send_message("Введите текст титула.", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        await asyncio.to_thread(grant_title, interaction.guild_id, member.id, interaction.user.id, name, " ".join((reason or "").split()))
        await interaction.edit_original_response(
            content=f"{member.mention} получил титул «{discord.utils.escape_markdown(name)}».",
            allowed_mentions=NO_MENTIONS,
        )

    @titles.command(name="revoke", description="Отозвать титул участника")
    @app_commands.checks.has_permissions(administrator=True)
    @slash_command_check("title revoke")
    @app_commands.describe(member="У кого отозвать титул", title="Выберите выданный титул")
    async def revoke(interaction: discord.Interaction, member: discord.Member, title: int):
        await interaction.response.defer(ephemeral=True, thinking=True)
        revoked = await asyncio.to_thread(revoke_title, interaction.guild_id, member.id, title, interaction.user.id)
        await interaction.edit_original_response(content="Титул отозван." if revoked else "У этого участника нет такого титула.")

    @revoke.autocomplete("title")
    async def _revoke_autocomplete(interaction: discord.Interaction, current: str):
        member = interaction.namespace.member
        if not interaction.permissions.administrator or not getattr(member, "id", None):
            return []
        entries, _ = await asyncio.to_thread(read_titles, interaction.guild_id, member.id)
        return [
            app_commands.Choice(name=f"{title.title} · #{title.id}", value=title.id)
            for title in entries
            if current.casefold() in f"{title.title} #{title.id}".casefold()
        ][:25]

    bot.tree.add_command(titles)
