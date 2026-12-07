"""Карточка GPT Art и действия, доступные после перезапуска бота."""

import asyncio
import io
import logging
from time import monotonic
from uuid import uuid4

import discord
from discord.ext import commands
from sqlalchemy.exc import SQLAlchemyError

from models.art_prompt import ArtPrompt
from services.yandex_gpt_art import generate_and_save_image
from utils.database import get_session
from utils.errors import translate_yandex_error

ART_PROMPT_LIMIT = 1800
_LEGACY_PROMPT_COMPONENT_ID = 101
_COOLDOWN = commands.CooldownMapping.from_cooldown(2, 60, lambda interaction: interaction.user.id)
_ACTIVE_USERS: set[int] = set()


def _save_prompt(prompt: str) -> str:
    prompt_id = uuid4().hex
    with get_session() as session:
        session.add(ArtPrompt(id=prompt_id, prompt=prompt))
    return prompt_id


def _read_prompt(prompt_id: str) -> str | None:
    with get_session() as session:
        row = session.get(ArtPrompt, prompt_id)
        return row.prompt if row else None


async def render_art(interaction: discord.Interaction, prompt: str) -> None:
    prompt = prompt.strip()
    if not prompt or len(prompt) > ART_PROMPT_LIMIT:
        await interaction.response.send_message(f"Введите промпт длиной до {ART_PROMPT_LIMIT} символов.", ephemeral=True)
        return

    cache = getattr(interaction.client, "config_cache", None)
    if cache and not cache.is_command_enabled(interaction.guild_id, "slash", "gpt_art"):
        await interaction.response.send_message("Генерация изображений отключена на этом сервере.", ephemeral=True)
        return

    user_id = interaction.user.id
    if user_id in _ACTIVE_USERS:
        await interaction.response.send_message("Ваше изображение уже генерируется.", ephemeral=True)
        return
    retry_after = _COOLDOWN.update_rate_limit(interaction, current=monotonic())
    if retry_after is not None:
        await interaction.response.send_message(f"Следующий запрос можно отправить через {int(retry_after) + 1} сек.", ephemeral=True)
        return

    _ACTIVE_USERS.add(user_id)
    try:
        await interaction.response.defer(thinking=True)
        image_url, image_bytes = await generate_and_save_image(prompt, interaction.user.name)
        prompt_id = await asyncio.to_thread(_save_prompt, prompt)
        attachments = []
        media = image_url
        if len(image_bytes) <= interaction.filesize_limit:
            media = discord.File(io.BytesIO(image_bytes), filename=f"gptart-{uuid4().hex[:12]}.jpeg")
            attachments.append(media)
        view = ImageView(media, image_url, prompt_id)
        await interaction.edit_original_response(attachments=attachments, view=view, allowed_mentions=discord.AllowedMentions.none())
    except Exception as error:
        logging.warning("Ошибка GPT Art (%s)", type(error).__name__, exc_info=not isinstance(error, (ValueError, SQLAlchemyError)))
        message = translate_yandex_error(str(error)) if isinstance(error, ValueError) else "Не удалось сгенерировать изображение."
        if interaction.response.is_done():
            await interaction.edit_original_response(content=message)
        else:
            await interaction.response.send_message(message, ephemeral=True)
    finally:
        _ACTIVE_USERS.discard(user_id)


class ArtPromptModal(discord.ui.Modal, title="Изменить промпт"):
    def __init__(self, prompt: str):
        super().__init__(timeout=300)
        self.prompt = discord.ui.TextInput(style=discord.TextStyle.paragraph, default=prompt, max_length=ART_PROMPT_LIMIT)
        self.add_item(discord.ui.Label(text="Промпт", component=self.prompt))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await render_art(interaction, self.prompt.value)


class ArtAction(
    discord.ui.DynamicItem[discord.ui.Button], template=r"primate:art:(?P<action>show|edit|retry)(?::(?P<prompt_id>[0-9a-f]{32}))?",
):
    def __init__(self, action: str, prompt_id: str | None = None):
        self.action = action
        self.prompt_id = prompt_id
        custom_id = f"primate:art:{action}"
        if prompt_id:
            custom_id = f"{custom_id}:{prompt_id}"
        super().__init__(
            discord.ui.Button(
                label={"show": "Показать промпт", "edit": "Изменить промпт", "retry": "Ещё вариант"}[action],
                custom_id=custom_id,
                style=discord.ButtonStyle.primary if action == "edit" else discord.ButtonStyle.secondary,
            )
        )

    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(match["action"], match["prompt_id"])

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.prompt_id:
            try:
                # Для открытия модального окна нужно уложиться в срок ответа Discord.
                async with asyncio.timeout(1.5):
                    prompt = await asyncio.to_thread(_read_prompt, self.prompt_id)
            except (TimeoutError, SQLAlchemyError) as error:
                logging.warning("Не удалось прочитать промпт GPT Art (%s)", type(error).__name__)
                prompt = None
        else:
            component = self.view.find_item(_LEGACY_PROMPT_COMPONENT_ID) if self.view else None
            prompt = component.content if isinstance(component, discord.ui.TextDisplay) else None

        if prompt is None:
            await interaction.response.send_message("Промпт в этой карточке недоступен.", ephemeral=True)
            return
        if self.action == "show":
            await interaction.response.send_message(prompt, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
        elif self.action == "edit":
            await interaction.response.send_modal(ArtPromptModal(prompt))
        else:
            await render_art(interaction, prompt)


class ImageView(discord.ui.LayoutView):
    def __init__(self, image: discord.File | str, image_url: str, prompt_id: str):
        super().__init__(timeout=None)
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay("## GPT Art"),
                discord.ui.MediaGallery(discord.MediaGalleryItem(image, description="Сгенерированное изображение")),
                discord.ui.ActionRow(ArtAction("show", prompt_id), ArtAction("edit", prompt_id)),
                discord.ui.ActionRow(ArtAction("retry", prompt_id), discord.ui.Button(label="Скачать", url=image_url)),
                accent_colour=discord.Colour.blurple(),
            )
        )
