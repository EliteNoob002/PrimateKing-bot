"""Интеграция с Yandex GPT API"""

import asyncio
import logging

import aiohttp

from services.config_cache import get_global_config_cache
from utils.bootstrap_settings import load_bootstrap_settings


async def yandexgpt(user_input):
    """Отправляет запрос к Yandex GPT API"""
    settings = load_bootstrap_settings()
    if not settings.yandex_api_key or not settings.yandex_folder_id:
        logging.error("Yandex GPT не настроен: задайте YANDEX_API_KEY и YANDEX_FOLDER_ID")
        return "Yandex GPT не настроен"

    cache = get_global_config_cache()
    max_tokens = await asyncio.to_thread(cache.get_bot_setting, "api_tokens", 500) if cache else 500

    url = "https://llm.api.cloud.yandex.net/foundationModels/v1/completion"

    data = {
        "modelUri": f"gpt://{settings.yandex_folder_id}/yandexgpt-lite",
        "completionOptions": {
            "stream": False,
            "temperature": 0.6,
            "maxTokens": max_tokens,
        },
        "messages": [
            {"role": "system", "text": "Ты дружелюбный помощник, но запрос одноразовый и тебе не смогут ответить"},
            {"role": "user", "text": user_input},
        ],
    }

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Api-Key {settings.yandex_api_key}",
        "x-folder-id": settings.yandex_folder_id,
    }
    try:
        timeout = aiohttp.ClientTimeout(total=30, connect=5)
        async with aiohttp.ClientSession(timeout=timeout) as session, session.post(url, headers=headers, json=data) as response:
            response.raise_for_status()
            payload = await response.json()
            return payload["result"]["alternatives"][0]["message"]["text"]
    except (aiohttp.ClientError, TimeoutError, ValueError, KeyError, IndexError, TypeError) as error:
        logging.warning("Ошибка ответа YandexGPT: %s (HTTP %s)", type(error).__name__, getattr(error, "status", "—"))
        return "Не удалось получить ответ от YandexGPT. Попробуйте позже."
