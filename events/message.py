"""Обработчики событий сообщений"""

import logging
from datetime import datetime, timezone
from io import BytesIO, StringIO

import discord

from models.user import User
from utils.database import get_session
from utils.decorators import function_enabled_check

IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp")


async def _download_attachments(attachments):
    """Скачивает вложения удалённого сообщения, пока их CDN-ссылки ещё живы."""
    files = []
    failed_names = []
    for att in attachments:
        try:
            data = await att.read()
        except discord.HTTPException as exc:
            logging.warning("Не удалось скачать вложение удалённого сообщения %s: %s", att.url, exc)
            failed_names.append(att.filename)
            continue
        files.append(discord.File(BytesIO(data), filename=att.filename))
    return files, failed_names


async def _send_log(log_channel, embed, files=None):
    """Отправляет embed лога, при провале из-за вложений повторяет без них."""
    try:
        await log_channel.send(embed=embed, files=files or None)
    except discord.HTTPException as exc:
        logging.warning("Не удалось отправить вложения удалённого сообщения в лог: %s", exc)
        await log_channel.send(embed=embed)


async def _resolve_log_channel(bot, guild, channel_id):
    """Ищет текстовый канал логов: кэш guild → кэш бота → fetch API."""
    if guild is None or channel_id is None:
        return None

    channel = guild.get_channel(channel_id) or bot.get_channel(channel_id)
    if isinstance(channel, discord.abc.Messageable):
        return channel

    try:
        fetched = await bot.fetch_channel(channel_id)
        if isinstance(fetched, discord.abc.Messageable):
            return fetched
    except discord.DiscordException:
        logging.debug("fetch_channel(%s) не удался", channel_id, exc_info=True)

    return None


def setup_message_events(bot):
    """Регистрирует события сообщений"""

    @bot.event
    async def on_message(message):
        """Обработка сообщений с упоминанием 'primateking1488'"""
        if "primateking1488" in message.content.lower():
            with get_session() as session:
                user = session.query(User).filter(User.id == message.author.id).first()
                if user is None:
                    user = User(id=message.author.id, name=message.author.name, count=1, admin="0")
                    session.add(user)
                    await message.channel.send(f"{message.author.mention} Пошёл нахуй!")
                else:
                    user.count += 1
                    await message.channel.send(f"{message.author.mention} Пошёл нахуй!")
        await bot.process_commands(message)

    async def on_message_gifs(message):
        """Обработка сообщений с GIF"""
        if message.author == bot.user:
            return

        cache = getattr(bot, "config_cache", None)
        gif_urls = cache.get_bot_setting("gif_urls", []) if cache else []

        for gif_url in gif_urls:
            if gif_url in message.content:
                await message.reply(gif_url)
                return

        for attachment in message.attachments:
            if attachment.url.endswith(".gif") and attachment.url in gif_urls:
                await message.reply(attachment.url)
                return

    decorated_on_message = function_enabled_check("on_message_gifs")(on_message_gifs)
    bot.add_listener(decorated_on_message, "on_message")

    @bot.event
    async def on_message_delete(message):
        """Логирование удалённых сообщений"""
        if message.author.bot:
            return

        files, failed_downloads = await _download_attachments(message.attachments)

        cache = getattr(bot, "config_cache", None)
        guild_id = message.guild.id if message.guild else None
        channel_id = cache.get_log_channel_id(guild_id) if cache else None
        log_channel = await _resolve_log_channel(bot, message.guild, channel_id)
        if not log_channel:
            if not channel_id:
                logging.warning(
                    "Канал логов удалённых сообщений не настроен (guild_id=%s). "
                    "Задайте log_channel_id для сервера или глобально "
                    "(deleted_messages_channel / log_channel_id в разделе «Глобальные»).",
                    guild_id,
                )
            else:
                logging.warning(
                    "Не удалось найти канал логов удалённых сообщений (guild_id=%s, channel_id=%s). Проверьте ID канала и права бота.",
                    guild_id,
                    channel_id,
                )
            return

        author_info = f"{message.author} (ID: {message.author.id})"
        channel_info = f"#{message.channel.name} (ID: {message.channel.id})"
        created_info = str(message.created_at)
        message_id = message.id
        attachments = "\n               ".join(att.filename for att in message.attachments) if message.attachments else "Нет"
        if failed_downloads:
            attachments += f"\n(не удалось сохранить: {', '.join(failed_downloads)})"
        text = message.content or ""

        embed = discord.Embed(title="🗑️ Сообщение удалено", color=discord.Color.red(), timestamp=datetime.now(timezone.utc))
        embed.add_field(name="Автор", value=author_info, inline=False)
        embed.add_field(name="Канал", value=channel_info, inline=False)
        embed.add_field(name="Вложения", value=attachments, inline=False)
        embed.set_footer(text=f"ID сообщения: {message_id}")

        first_image = next((f for f in files if f.filename.lower().endswith(IMAGE_EXTENSIONS)), None)
        if first_image:
            embed.set_image(url=f"attachment://{first_image.filename}")

        if 0 < len(text) <= 1000:
            embed.add_field(name="Содержимое", value=text, inline=False)
            await _send_log(log_channel, embed, files)

            logging.info(
                f"Удалено сообщение от {author_info} в {channel_info}\n"
                f"────────────────────────────────────────────────────────\n"
                f"Время:        {created_info}\n"
                f"Содержимое:   {repr(text)}\n"
                f"Вложения:     {attachments}\n"
                f"────────────────────────────────────────────────────────"
            )

        elif len(text) > 1000:
            await _send_log(log_channel, embed, files)

            file_buffer = StringIO(text)
            file = discord.File(fp=file_buffer, filename=f"deleted_message_{message_id}.txt")
            await log_channel.send(file=file)

            logging.info(
                f"Удалено длинное сообщение от {author_info} в {channel_info}\n"
                f"────────────────────────────────────────────────────────\n"
                f"Время:        {created_info}\n"
                f"Содержимое:   [сохранено как файл deleted_message_{message_id}.txt]\n"
                f"Вложения:     {attachments}\n"
                f"────────────────────────────────────────────────────────"
            )

        else:
            await _send_log(log_channel, embed, files)

            logging.info(
                f"Удалено сообщение без текста от {author_info} в {channel_info}\n"
                f"────────────────────────────────────────────────────────\n"
                f"Время:        {created_info}\n"
                f"Содержимое:   [нет текста]\n"
                f"Вложения:     {attachments}\n"
                f"────────────────────────────────────────────────────────"
            )
