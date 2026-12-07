"""Slash команды бота"""

import asyncio
import logging
import random
from typing import Optional

import aiohttp
import discord
from discord import app_commands

from models.user import User
from services.ssh import execute_ssh_command
from services.telegram import await_telegram_notification
from services.yandex_gpt import yandexgpt
from ui.views import ART_PROMPT_LIMIT, render_art
from utils.bootstrap_settings import load_bootstrap_settings
from utils.database import get_session
from utils.decorators import slash_command_check

settings = load_bootstrap_settings()


def _read_count(user_id: int) -> int:
    with get_session() as session:
        return session.query(User.count).filter_by(id=user_id).scalar() or 0


async def _show_count(interaction: discord.Interaction, member: discord.Member) -> None:
    await interaction.response.defer()
    if member.id == settings.bot_id:
        result = "Его невозможно послать"
    else:
        count = await asyncio.to_thread(_read_count, member.id)
        result = f"### {count:,}\nПослали".replace(",", "\u00a0")
    name = discord.utils.escape_markdown(member.display_name)
    view = discord.ui.LayoutView().add_item(
        discord.ui.Container(
            discord.ui.Section(
                discord.ui.TextDisplay(f"**Статистика примата**\n{name}"),
                discord.ui.TextDisplay(result),
                accessory=discord.ui.Thumbnail(member.display_avatar.url),
            ),
            accent_colour=discord.Colour.gold(),
        )
    )
    await interaction.edit_original_response(view=view, allowed_mentions=discord.AllowedMentions.none())


async def _show_avatar(interaction: discord.Interaction, member: discord.Member) -> None:
    avatar_url = member.display_avatar.with_size(1024).url
    card = discord.Embed(title=f"Аватар · {member.display_name}", colour=discord.Colour.blurple())
    card.set_image(url=avatar_url)
    view = discord.ui.View().add_item(discord.ui.Button(label="Открыть оригинал", url=avatar_url))
    await interaction.response.send_message(embed=card, view=view, allowed_mentions=discord.AllowedMentions.none())


async def check_image(url: str) -> bool:
    """Проверяет доступность изображения по URL"""
    async with aiohttp.ClientSession() as session:
        try:
            async with session.get(url) as response:
                return response.status == 200
        except Exception as e:
            logging.error(f"Ошибка при проверке изображения: {e}")
            return False


async def send_blin(target_user: discord.User, channel: discord.TextChannel, user: discord.User, text: Optional[str] = None, bot=None):
    """Отправляет блин с говном"""
    logging.info("Выполнение функции send_blin начато")
    image_url = None
    try:
        cache = getattr(bot, "config_cache", None) if bot else None
        pancake_urls = cache.get_bot_setting("pancake_url", []) if cache else []
        if not pancake_urls:
            raise ValueError("Список pancake_url пуст")
        image_url = random.choice(pancake_urls)

        if not await check_image(image_url):
            raise ValueError("Картинка блина по URL не доступна")

        await channel.send(content=f"{target_user.mention}, вам пришёл блин с говном от {user.mention} ")

        embed = discord.Embed()
        embed.set_image(url=image_url)
        if text:
            embed.set_footer(text=text)
        await channel.send(embed=embed)
    except Exception as e:
        if isinstance(e, ValueError):
            if image_url:
                logging.error(f"Картинка блина по URL {image_url} не доступна")
            else:
                logging.error("Картинка блина не доступна: список pancake_url пуст или произошла ошибка при выборе URL")
        else:
            logging.error("Ошибка при выполнении функции send_blin ", exc_info=True)
        raise

    logging.info("Функция send_blin выполнена")


def setup_slash_commands(bot):
    """Регистрирует все slash команды"""

    @bot.tree.command(name="sas", description="Хочешь посасать?")
    @slash_command_check()
    async def sas(interaction: discord.Interaction):
        author = interaction.user
        logging.info(f"{author.mention} {author.name} использовал команду sas")
        await interaction.response.send_message(f"{author.mention} соси")

    @bot.tree.command(name="count", description="Посмотреть статистику примата")
    @app_commands.guild_only()
    @slash_command_check()
    @app_commands.describe(target="Чью статистику показать. По умолчанию — вашу")
    async def count(interaction: discord.Interaction, target: discord.Member | None = None):
        await _show_count(interaction, target or interaction.user)

    @bot.tree.command(name="avatar", description="Показать аватар участника сервера")
    @app_commands.guild_only()
    @slash_command_check()
    @app_commands.describe(target="Чей аватар показать. По умолчанию — ваш")
    async def avatar(interaction: discord.Interaction, target: discord.Member | None = None):
        await _show_avatar(interaction, target or interaction.user)

    @bot.tree.context_menu(name="Показать аватар")
    @app_commands.guild_only()
    @slash_command_check("avatar")
    async def avatar_menu(interaction: discord.Interaction, target: discord.Member):
        await _show_avatar(interaction, target)

    @bot.tree.context_menu(name="Статистика примата")
    @app_commands.guild_only()
    @slash_command_check("count")
    async def count_menu(interaction: discord.Interaction, target: discord.Member):
        await _show_count(interaction, target)

    @bot.tree.command(name="poslat", description="Можно послать кого то нахуй")
    @slash_command_check()
    @app_commands.describe(target="Выберите цель")
    async def poslat(interaction: discord.Interaction, target: discord.Member):
        logging.info(f"{interaction.user.mention} {interaction.user.name} использовал команду poslat")
        str(target.id)
        target_name = target.name
        if target.id == settings.bot_id:
            embed = discord.Embed(title=("Не был послан нахуй"), description=f"{interaction.user.mention} себя пошли нахуй", color=0xFF0000)
            embed.set_thumbnail(url=interaction.user.avatar)
            await interaction.response.send_message(embed=embed)
        else:
            with get_session() as session:
                user = session.query(User).filter(User.id == target.id).first()
                if user is None:
                    user = User(id=target.id, name=target_name, count=1, admin="0")
                    session.add(user)
                    embed = discord.Embed(
                        title=f"{target.name} был послан нахуй",
                        description=f"{target.mention} тебя послал {interaction.user.mention}",
                        color=0xFF0000,
                    )
                    embed.set_thumbnail(url=interaction.user.avatar)
                    await interaction.response.send_message(embed=embed)
                else:
                    user.count += 1
                    embed = discord.Embed(
                        title=f"{target.name} был послан нахуй",
                        description=f"{target.mention} тебя послал {interaction.user.mention}",
                        color=0xFF0000,
                    )
                    embed.set_thumbnail(url=interaction.user.avatar)
                    await interaction.response.send_message(embed=embed)

    @bot.tree.command(name="restartbot", description="Перезапуск бота")
    @slash_command_check()
    async def restart(interaction: discord.Interaction):
        if interaction.user.id == settings.discord_owner_id:
            logging.info(f"{interaction.user.mention} {interaction.user.name} использовал команду restartbot")
            await await_telegram_notification(
                f"{interaction.user.name} (id={interaction.user.id}) выполнил /restartbot.",
                title="✅ Админ",
            )
            await interaction.response.send_message(f"Эй {interaction.user.mention}! Команда на перезапуск бота отправлена", ephemeral=True)
            execute_ssh_command("systemctl restart botdis.service")
        else:
            logging.info(f"{interaction.user.mention} {interaction.user.name} попытался использовать команду restart")
            await await_telegram_notification(
                f"{interaction.user.name} (id={interaction.user.id}) попытался вызвать /restartbot без прав.",
                title="⚠️ Внимание",
            )
            await interaction.response.send_message("У тебя нет доступа к этой команде", ephemeral=True)

    @bot.tree.command(name="telegram_test", description="Тестовое уведомление в Telegram (только админ)")
    @slash_command_check()
    async def telegram_test(interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        if interaction.user.id != settings.discord_owner_id:
            await interaction.followup.send("У тебя нет доступа к этой команде.", ephemeral=True)
            return
        logging.info(
            "%s %s вызвал telegram_test",
            interaction.user.mention,
            interaction.user.name,
        )
        await await_telegram_notification(
            "Проверка канала: если вы видите это сообщение, отправка из бота работает.",
            title="🔔 Тест Telegram",
        )
        await interaction.followup.send(
            "Запрос отправки в Telegram выполнен. Проверьте чат (при ошибке смотрите py_log.log).",
            ephemeral=True,
        )

    @bot.tree.command(name="help", description="Список доступных команд")
    @slash_command_check()
    async def help_command(interaction: discord.Interaction):
        logging.info(f"{interaction.user.mention} {interaction.user.name} использовал команду help")
        cache = getattr(bot, "config_cache", None)
        if cache is None:
            await interaction.response.send_message(
                "⚠️ Не удалось загрузить список команд",
                ephemeral=True,
            )
            return

        guild_id = interaction.guild.id if interaction.guild else None
        command_list = []

        for command in bot.tree.walk_commands():
            if not isinstance(command, discord.app_commands.Command):
                continue
            if cache.is_command_enabled(guild_id, "slash", command.name):
                desc = command.description or ""
                command_list.append(f"/{command.name} - {desc}")

        embed = discord.Embed(
            title="📜 Доступные команды",
            description="\n".join(command_list) or "Нет доступных команд",
            color=0x00FF00,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @bot.tree.command(name="gpt", description="GPT Запрос")
    @slash_command_check()
    @app_commands.describe(user_input="Введите запрос")
    async def gpt(interaction: discord.Interaction, user_input: str):
        await interaction.response.defer()
        answer = await yandexgpt(user_input)
        message = f"**Запрос**\n{user_input}\n\n**Ответ GPT**\n{answer}"
        for index in range(0, len(message), 1900):
            await interaction.followup.send(message[index : index + 1900], allowed_mentions=discord.AllowedMentions.none())

    @bot.tree.command(name="gpt_art", description="Сгенерировать изображение по промпту")
    @slash_command_check()
    @app_commands.describe(user_input="Опишите изображение")
    async def gpt_art(interaction: discord.Interaction, user_input: app_commands.Range[str, 1, ART_PROMPT_LIMIT]):
        await render_art(interaction, user_input)

    @bot.tree.command(name="send_blin", description="Отправить блин с говном")
    @slash_command_check()
    @app_commands.describe(target="Выберите цель")
    @app_commands.describe(text="Сообщение под картинкой. Необязательно")
    async def send_message_command(interaction: discord.Interaction, target: discord.User, text: Optional[str] = None):
        if text:
            logging.info(
                f"{interaction.user.mention} {interaction.user.name} использовал команду send_blin. "
                f"Цель: {target.mention} {target.name}. Сообщение {text}"
            )
        else:
            logging.info(
                f"{interaction.user.mention} {interaction.user.name} использовал команду send_blin. Цель: {target.mention} {target.name}"
            )
        channel = interaction.channel
        user = interaction.user

        try:
            await send_blin(target, channel, user, text, bot=bot)
            await interaction.response.send_message(f"Посылка для {target.mention} доставлена", ephemeral=True)
        except ValueError as e:
            await interaction.response.send_message(f"Ошибка: {e}", ephemeral=True)
        except Exception as e:
            await interaction.response.send_message("Произошла ошибка при отправке блина", ephemeral=True)
            logging.error(f"Произошла ошибка: {e}")

        logging.info("Комманда send_blin выполнена")
