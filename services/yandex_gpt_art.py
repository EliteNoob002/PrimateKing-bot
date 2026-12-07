"""Генерация изображений через Yandex AI Studio Images API (Alice AI ART, OpenAI-совместимый синхронный API)"""

import base64
import logging
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

import aiohttp

from services.telegram import schedule_notify_api_panel_unreachable
from utils.bootstrap_settings import load_bootstrap_settings

url_generate = "https://ai.api.cloud.yandex.net/v1/images/generations"


def _auth_headers():
    settings = load_bootstrap_settings()
    return {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {settings.yandex_api_key}",
    }


async def request_image_generation(session, user_input):
    """Отправляет запрос на генерацию изображения и синхронно возвращает base64 картинки"""
    settings = load_bootstrap_settings()
    data = {
        "model": f"art://{settings.yandex_folder_id}/aliceai-image-art-3.0",
        "prompt": user_input,
    }

    async with session.post(url_generate, headers=_auth_headers(), json=data) as response:
        response_json = await response.json()

        if response.status == 200:
            try:
                image_base64 = response_json["data"][0]["b64_json"]
            except (KeyError, IndexError, TypeError) as error:
                raise RuntimeError("Неожиданный формат ответа Images API") from error
            logging.info("Сгенерированная картинка получена")
            return image_base64
        elif "error" in response_json:
            error_body = response_json["error"]
            error_text = error_body.get("message", str(error_body)) if isinstance(error_body, dict) else str(error_body)
            logging.warning("Ошибка генерации изображения: %s", error_text)
            raise ValueError(error_text)
        else:
            logging.error(f"Неизвестная ошибка: {response.status}, Тело: {await response.text()}")
            raise Exception("Неизвестная ошибка при генерации изображения")


async def _handle_upload_error(status: int, error_body: dict) -> None:
    """Разбирает envelope ошибки WaifuFiles API и бросает подходящее исключение."""
    settings = load_bootstrap_settings()
    code = error_body.get("code", "")
    message = error_body.get("message", f"HTTP {status}")
    request_id = error_body.get("request_id", "unknown")
    logging.error(
        "Ошибка загрузки файла: HTTP %s, code=%s, message=%s, request_id=%s",
        status,
        code,
        message,
        request_id,
    )

    if status == 410 and code == "endpoint_removed":
        logging.error(
            "Конфигурационная ошибка: бот вызывает удалённый POST /upload (request_id=%s)",
            request_id,
        )
        raise RuntimeError("Конфигурационная ошибка: устаревший URL загрузки файлов.")

    if status in (401, 403):
        exc = RuntimeError(f"{code}: {message} (request_id={request_id})")
        schedule_notify_api_panel_unreachable(
            "WaifuFiles upload",
            "upload_to_server",
            exc,
            settings.webupload_base or "",
        )
        raise RuntimeError("Ошибка авторизации загрузки. Обратитесь к администратору.")

    if status == 400:
        raise ValueError(message)

    raise RuntimeError(f"{code}: {message} (request_id={request_id})")


async def upload_to_server(file_path, user):
    """Загружает изображение на сервер через WaifuFiles API v1"""
    settings = load_bootstrap_settings()
    if not settings.webupload_base or not settings.webupload_api_key:
        raise RuntimeError("Webupload не настроен: задайте WEBUPLOAD_BASE и WEBUPLOAD_API_KEY")

    base = settings.webupload_base.rstrip("/")
    url = f"{base}/api/v1/files/upload"
    upload_headers = {"X-API-Key": settings.webupload_api_key}
    timeout = aiohttp.ClientTimeout(total=30)

    async with aiohttp.ClientSession() as session:
        with open(file_path, "rb") as file:
            original_filename = os.path.basename(file_path)
            data = aiohttp.FormData()
            data.add_field(
                "files",
                file,
                filename=original_filename,
                content_type="image/jpeg",
            )
            data.add_field("source", "discord")
            data.add_field("uploaded_by", user)
            data.add_field("manual_check", "false")

            async with session.post(
                url,
                data=data,
                headers=upload_headers,
                timeout=timeout,
            ) as response:
                if response.status == 200:
                    response_data = await response.json()
                    file_url = response_data["files"][0]["url"]
                    logging.info("Файл %s сохранен на сервере", file_url)
                    return file_url

                try:
                    error_body = await response.json()
                except (aiohttp.ContentTypeError, ValueError):
                    error_body = {}
                await _handle_upload_error(response.status, error_body)


async def generate_and_save_image(user_input: str, user: str) -> tuple[str, bytes]:
    """Возвращает ссылку для скачивания и исходные байты для Discord."""
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120, connect=10)) as session:
        image_base64 = await request_image_generation(session, user_input)

    image_data = base64.b64decode(image_base64)
    filename = re.sub(r"[^a-zA-Z0-9_-]", "_", user)[:40] or "discord"
    with TemporaryDirectory(prefix="primateking-art-") as temp_dir:
        image_path = Path(temp_dir, f"{filename}.jpeg")
        image_path.write_bytes(image_data)
        image_url = await upload_to_server(image_path, user)
    return image_url, image_data
