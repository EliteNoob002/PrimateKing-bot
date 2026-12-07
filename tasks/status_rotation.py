"""Ротация статусов бота"""

import logging
import random

import discord
from discord import ActivityType, Status
from discord.ext import tasks


def create_rotate_status_task(bot):
    """Создаёт задачу ротации статуса для конкретного бота"""

    @tasks.loop(seconds=5)
    async def rotate_status():
        await bot.wait_until_ready()

        cache = getattr(bot, "config_cache", None)
        if cache is None:
            return

        pools = (
            (ActivityType.playing, cache.get_bot_setting("status_playing", [])),
            (ActivityType.watching, cache.get_bot_setting("status_watching", [])),
            (ActivityType.listening, cache.get_bot_setting("status_listening", [])),
        )

        rotate_status.change_interval(seconds=max(1, int(cache.get_bot_setting("time_sleep", 5))))
        valid_pools = [(t, names) for t, names in pools if names]
        if not valid_pools:
            return

        act_type, names = random.choice(valid_pools)
        name = random.choice(names)

        try:
            if not bot.is_ready():
                return
            await bot.change_presence(status=Status.online, activity=discord.Activity(name=name, type=act_type))
        except (OSError, discord.DiscordException):
            logging.warning("Не удалось сменить статус Discord", exc_info=True)

    return rotate_status
