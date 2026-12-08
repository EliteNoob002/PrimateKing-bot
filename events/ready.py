"""Одноразовые действия после первого подключения к Discord."""

import asyncio
import logging
import os
import socket

import aiohttp

from services.api_sync import PanelSyncResult, send_commands_to_api
from services.guild_sync import sync_guild_names_from_discord
from tasks.status_rotation import create_rotate_status_task
from utils.bootstrap_settings import load_bootstrap_settings
from utils.proxy import get_proxy, startup_log


def _notify_systemd_ready() -> None:
    address = os.getenv("NOTIFY_SOCKET")
    if not address:
        return
    if address.startswith("@"):
        address = "\0" + address[1:]
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as notifier:
        notifier.sendto(b"READY=1", address)


async def _post_discord_webhook(url: str, content: str) -> None:
    proxy, proxy_auth = get_proxy()
    async with (
        aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session,
        session.post(url, json={"content": content}, proxy=proxy, proxy_auth=proxy_auth) as response,
    ):
        response.raise_for_status()


def setup_ready_event(bot):
    """Запускает ротацию, уведомления и синхронизацию один раз на процесс."""
    initialized = False
    rotate_status = create_rotate_status_task(bot)

    @bot.event
    async def on_ready():
        nonlocal initialized
        if initialized:
            return
        initialized = True

        startup_log.info("Discord Gateway: бот готов (%s, ID %s)", bot.user, bot.user.id)
        try:
            rotate_status.start()
        except Exception:
            logging.exception("Ошибка при запуске ротации статуса")

        try:
            discord_result = await asyncio.wait_for(bot.tree.sync(), timeout=20)
        except Exception:
            discord_result = None
            startup_log.exception("Discord REST: не удалось синхронизировать команды")
        else:
            startup_log.info("Discord REST: команды зарегистрированы (%s)", len(discord_result))
            if rotate_status.is_running():
                _notify_systemd_ready()

        settings = load_bootstrap_settings()
        jobs = {
            "имена серверов": asyncio.to_thread(sync_guild_names_from_discord, bot),
            "каталог панели": asyncio.to_thread(send_commands_to_api, bot),
        }
        for label, url in (("DEV", settings.webhook_dev), ("PK", settings.webhook_pk)):
            if url:
                jobs[f"вебхук {label}"] = _post_discord_webhook(url, f"Бот {bot.user} запущен")

        results = dict(zip(jobs, await asyncio.gather(*jobs.values(), return_exceptions=True)))
        for label, result in results.items():
            if isinstance(result, BaseException):
                logging.error("Ошибка при запуске (%s)", label, exc_info=result)

        panel_result = results["каталог панели"]
        startup_log.info(
            "Итог запуска · Команд в Discord — %s · Синхронизация с панелью — %s · Ротация статуса — %s",
            len(discord_result) if isinstance(discord_result, list) else "ошибка регистрации",
            panel_result.value if isinstance(panel_result, PanelSyncResult) else PanelSyncResult.FAILED.value,
            "запущена" if rotate_status.is_running() else "не работает",
        )
