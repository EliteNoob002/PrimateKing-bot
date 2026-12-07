import asyncio
from types import SimpleNamespace

import aiohttp
import pytest

from utils import proxy


def test_proxy_credentials_are_passed_separately(monkeypatch):
    settings = SimpleNamespace(discord_proxy_enabled=True, discord_proxy_url="http://dev:p%40ss@proxy.example:3128")
    monkeypatch.setattr(proxy, "load_bootstrap_settings", lambda: settings)

    address, auth = proxy.get_proxy()

    assert address == "http://proxy.example:3128"
    assert auth == aiohttp.BasicAuth("dev", "p@ss")


@pytest.mark.parametrize("address", ["", "socks5://proxy.example:3128", "http://proxy.example:65536"])
def test_enabled_proxy_rejects_an_invalid_address(monkeypatch, address):
    settings = SimpleNamespace(discord_proxy_enabled=True, discord_proxy_url=address)
    monkeypatch.setattr(proxy, "load_bootstrap_settings", lambda: settings)

    with pytest.raises(proxy.DiscordStartupError):
        proxy.get_proxy()


def test_tcp_success_does_not_hide_connect_auth_failure():
    async def reject_connect(reader, writer):
        try:
            request = await reader.readuntil(b"\r\n\r\n")
            if request.startswith(b"CONNECT discord.com:443 "):
                writer.write(b"HTTP/1.1 407 Proxy Authentication Required\r\nContent-Length: 0\r\n\r\n")
                await writer.drain()
        except asyncio.IncompleteReadError:
            pass
        finally:
            writer.close()
            await writer.wait_closed()

    async def check():
        server = await asyncio.start_server(reject_connect, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        async with server:
            with pytest.raises(proxy.DiscordStartupError, match=r"Прокси HTTPS: .*HTTP 407") as raised:
                await proxy.check_proxy(f"http://127.0.0.1:{port}", aiohttp.BasicAuth("dev", "secret"))
        assert "secret" not in str(raised.value)

    asyncio.run(check())
