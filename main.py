"""Точка входа Discord бота PrimateKing"""

import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

import aiohttp
import discord
from discord.ext import commands

from commands.prefix_commands import setup_prefix_commands
from commands.profile import setup_profile_commands
from commands.room import setup_room_commands
from commands.slash_commands import setup_slash_commands
from events.errors import setup_error_handlers
from events.message import setup_message_events
from events.ready import setup_ready_event
from services.config_cache import ConfigCache, set_global_config_cache
from services.guild_sync import setup_guild_sync_events
from services.voice_rooms import VoiceRoomManager
from services.voice_stats import VoiceTracker
from ui.views import ArtAction
from utils.bootstrap_settings import load_bootstrap_settings
from utils.database import _upgrade_bot_database, init_db
from utils.prefix import get_prefix
from utils.proxy import DiscordStartupError, check_proxy, describe_network_error, gateway_trace, get_proxy, startup_log


class JsonLogFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["stacktrace"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


settings = load_bootstrap_settings()

log_dir = Path("logs")
log_dir.mkdir(exist_ok=True)
handler = RotatingFileHandler(log_dir / "bot.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8")
handler.setFormatter(JsonLogFormatter())
logging.basicConfig(level=settings.log_level, handlers=[handler])
logger = logging.getLogger("bot")

if __name__ == "__main__":
    startup_console = logging.StreamHandler()
    startup_console.setLevel(logging.INFO)
    startup_console.setFormatter(logging.Formatter("[%(asctime)s] [%(levelname)-8s] %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S"))
    startup_log.addHandler(startup_console)
    discord.utils.setup_logging(root=False)
    release_dir = Path(__file__).resolve().parent.parent
    if os.getenv("NOTIFY_SOCKET") and (release_dir / ".rollback").is_file():
        startup_log.info("База данных: откат приложения, сохраняю текущую версию схемы")
    else:
        startup_log.info("База данных: применяю миграции бота")
        try:
            _upgrade_bot_database()
        except Exception:
            startup_log.exception("База данных: не удалось применить миграции")
            raise SystemExit(1) from None
        startup_log.info("База данных: миграции бота применены")

init_db()

description = """PrimateKing"""

intents = discord.Intents.default()
intents.message_content = True
try:
    proxy, proxy_auth = get_proxy()
except DiscordStartupError as error:
    if __name__ != "__main__":
        raise
    startup_log.error("%s", error)
    raise SystemExit(1) from None

bot = commands.Bot(
    command_prefix=get_prefix,
    owner_id=settings.discord_owner_id,
    intents=intents,
    proxy=proxy,
    proxy_auth=proxy_auth,
    http_trace=gateway_trace(),
)
bot.add_dynamic_items(ArtAction)

config_cache = ConfigCache(ttl_seconds=settings.config_cache_ttl_seconds)
try:
    config_cache.reload()
except Exception:
    logger.exception("ConfigCache: начальная перезагрузка не удалась")
bot.config_cache = config_cache
set_global_config_cache(config_cache)

bot.voice_tracker = VoiceTracker(bot)
bot.voice_tracker.register()
bot.voice_room_manager = VoiceRoomManager(bot)
bot.voice_room_manager.register()
setup_slash_commands(bot)
setup_profile_commands(bot)
setup_room_commands(bot)
setup_prefix_commands(bot)
setup_ready_event(bot)
setup_guild_sync_events(bot)
setup_message_events(bot)
setup_error_handlers(bot)


async def _run_bot() -> None:
    async with bot:
        if proxy:
            await check_proxy(proxy, proxy_auth)
        else:
            startup_log.info("Прокси отключён (DISCORD_PROXY_ENABLED=false). Подключаюсь напрямую")

        startup_log.info("Discord REST: начинаю авторизацию бота")
        try:
            async with asyncio.timeout(15):
                await bot.login(settings.discord_token)
        except discord.LoginFailure:
            raise DiscordStartupError("Discord REST: токен бота отклонён") from None
        except (discord.DiscordException, aiohttp.ClientError, OSError) as error:
            raise DiscordStartupError(f"Discord REST: {describe_network_error(error)}") from None

        startup_log.info("Discord REST: авторизация прошла. Подключаюсь к Gateway")
        try:
            await bot.connect(reconnect=True)
        finally:
            await bot.voice_tracker.disconnect()


if __name__ == "__main__":
    try:
        asyncio.run(_run_bot())
    except KeyboardInterrupt:
        pass
    except DiscordStartupError as error:
        startup_log.error("%s", error)
        raise SystemExit(1) from None
