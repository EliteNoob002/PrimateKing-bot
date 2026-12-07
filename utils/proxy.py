"""Настройка прокси и диагностика подключения Discord."""

import asyncio
import logging
import socket
from time import monotonic
from urllib.parse import unquote, urlsplit, urlunsplit

import aiohttp

from utils.bootstrap_settings import load_bootstrap_settings

startup_log = logging.getLogger("bot.startup")
_GATEWAY_ENDPOINT = "https://discord.com/api/v10/gateway"
_PROXY_TCP_TIMEOUT = 5
_PROXY_HTTPS_TIMEOUT = 10


class DiscordStartupError(RuntimeError):
    """Ошибка запуска, которую можно вывести без URL с секретами."""


def get_proxy() -> tuple[str | None, aiohttp.BasicAuth | None]:
    settings = load_bootstrap_settings()
    if not settings.discord_proxy_enabled:
        return None, None

    proxy = (settings.discord_proxy_url or "").strip()
    if not proxy:
        raise DiscordStartupError("Прокси включён, но DISCORD_PROXY_URL пуст")
    try:
        url = urlsplit(proxy)
        if url.scheme not in {"http", "https"} or not url.hostname:
            raise DiscordStartupError("DISCORD_PROXY_URL должен указывать на HTTP-прокси: http:// или https://")
        if url.port == 0 or url.path not in {"", "/"} or url.query or url.fragment:
            raise DiscordStartupError("DISCORD_PROXY_URL должен содержать адрес прокси без пути и параметров")
        if url.username is not None:
            auth = aiohttp.BasicAuth(unquote(url.username), unquote(url.password or ""))
        elif settings.discord_proxy_user is not None and settings.discord_proxy_pass is not None:
            auth = aiohttp.BasicAuth(settings.discord_proxy_user, settings.discord_proxy_pass)
        elif settings.discord_proxy_user or settings.discord_proxy_pass:
            raise DiscordStartupError("Укажите оба значения DISCORD_PROXY_USER и DISCORD_PROXY_PASS")
        else:
            auth = None
    except ValueError:
        raise DiscordStartupError("Некорректный адрес или учётные данные HTTP-прокси") from None

    return urlunsplit((url.scheme, url.netloc.rsplit("@", 1)[-1], "", "", "")), auth


def describe_network_error(error: Exception) -> str:
    if isinstance(error, aiohttp.ClientHttpProxyError):
        if error.status == 407:
            return "прокси отклонил аутентификацию (HTTP 407)"
        return f"прокси отклонил CONNECT (HTTP {error.status})"
    if isinstance(error, (socket.gaierror, aiohttp.ClientConnectorDNSError)):
        return "не удалось разрешить DNS-имя"
    if isinstance(error, aiohttp.ClientSSLError):
        return f"ошибка TLS ({type(error).__name__})"
    if isinstance(error, TimeoutError):
        return "истёк таймаут"
    status = getattr(error, "status", None)
    if isinstance(status, int):
        return f"HTTP {status} ({type(error).__name__})"
    errno = getattr(error, "errno", None)
    return f"{type(error).__name__}, код ОС {errno}" if isinstance(errno, int) else type(error).__name__


async def check_proxy(proxy: str, auth: aiohttp.BasicAuth | None) -> None:
    address = urlsplit(proxy)
    port = address.port or (443 if address.scheme == "https" else 80)
    startup_log.info("Прокси: проверяю DNS/TCP %s:%s", address.hostname, port)
    started = monotonic()
    try:
        async with asyncio.timeout(_PROXY_TCP_TIMEOUT):
            _, writer = await asyncio.open_connection(address.hostname, port)
            writer.close()
            await writer.wait_closed()
    except OSError as error:
        raise DiscordStartupError(f"Прокси DNS/TCP: {describe_network_error(error)} ({monotonic() - started:.1f} с)") from None

    startup_log.info("Прокси: TCP доступен (%.2f с). Проверяю HTTPS-туннель до Discord", monotonic() - started)
    started = monotonic()
    try:
        timeout = aiohttp.ClientTimeout(total=_PROXY_HTTPS_TIMEOUT)
        async with (
            aiohttp.ClientSession(timeout=timeout) as session,
            session.get(_GATEWAY_ENDPOINT, proxy=proxy, proxy_auth=auth, allow_redirects=False) as response,
        ):
            response.raise_for_status()
            data = await response.json()
            if response.status != 200 or not isinstance(data, dict) or not str(data.get("url", "")).startswith("wss://"):
                raise DiscordStartupError(f"Прокси HTTPS: неожиданный ответ Get Gateway (HTTP {response.status})")
    except (OSError, aiohttp.ClientError, ValueError) as error:
        raise DiscordStartupError(f"Прокси HTTPS: {describe_network_error(error)} ({monotonic() - started:.1f} с)") from None

    startup_log.info("Прокси: HTTPS-туннель работает, Discord Get Gateway вернул HTTP 200 (%.2f с)", monotonic() - started)


def gateway_trace() -> aiohttp.TraceConfig:
    """Наблюдает реальный WSS-запрос библиотеки без записи заголовков и кадров."""
    trace = aiohttp.TraceConfig()

    async def on_start(session, context, params):
        if params.url.scheme == "wss":
            startup_log.info("Discord Gateway: открываю WebSocket к %s", params.url.host)

    async def on_end(session, context, params):
        if params.url.scheme == "wss":
            startup_log.info("Discord Gateway: HTTP %s при открытии WebSocket", params.response.status)

    async def on_error(session, context, params):
        if params.url.scheme == "wss":
            startup_log.warning("Discord Gateway: ошибка WebSocket (%s)", describe_network_error(params.exception))

    trace.on_request_start.append(on_start)
    trace.on_request_end.append(on_end)
    trace.on_request_exception.append(on_error)
    return trace
