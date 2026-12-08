import asyncio
import logging
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest
import requests
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
from discord.ui.view import ViewStore
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from events import ready
from models.art_prompt import ArtPrompt
from services import api_sync, yandex_gpt
from services.api_sync import PanelSyncResult
from ui import views
from ui.views import ArtAction


@pytest.mark.parametrize(
    ("discord_synced", "panel_result", "rotation_running", "summary"),
    [
        (True, PanelSyncResult.SUCCESS, True, "Команд в Discord — 2 · Синхронизация с панелью — прошла · Ротация статуса — запущена"),
        (False, PanelSyncResult.SKIPPED, False, "ошибка регистрации · Синхронизация с панелью — пропущена · Ротация статуса — не работает"),
        (True, PanelSyncResult.FAILED, True, "Команд в Discord — 2 · Синхронизация с панелью — ошибка · Ротация статуса — запущена"),
    ],
)
def test_ready_initializes_once(monkeypatch, caplog, discord_synced, panel_result, rotation_running, summary):
    rotation = Mock(is_running=Mock(return_value=rotation_running))
    if not rotation_running:
        rotation.start.side_effect = RuntimeError("rotation failed")
    sync_panel = Mock(return_value=panel_result)
    sync_guilds = Mock()
    post_webhook = AsyncMock()
    monkeypatch.setattr(ready, "create_rotate_status_task", Mock(return_value=rotation))
    monkeypatch.setattr(ready, "load_bootstrap_settings", lambda: SimpleNamespace(webhook_dev="https://discord.com", webhook_pk=None))
    notify = Mock()
    monkeypatch.setattr(ready, "_notify_systemd_ready", notify)
    monkeypatch.setattr(ready, "_post_discord_webhook", post_webhook)
    monkeypatch.setattr(ready, "send_commands_to_api", sync_panel)
    monkeypatch.setattr(ready, "sync_guild_names_from_discord", sync_guilds)
    sync_finished = False

    async def sync_commands():
        nonlocal sync_finished
        await asyncio.sleep(0)
        if not discord_synced:
            raise RuntimeError("Discord unavailable")
        sync_finished = True
        return [object(), object()]

    sync = AsyncMock(side_effect=sync_commands)
    bot = SimpleNamespace(user=SimpleNamespace(id=1), tree=SimpleNamespace(sync=sync))
    bot.event = lambda event: setattr(bot, event.__name__, event)
    ready.setup_ready_event(bot)

    async def simulate_ready():
        def verify_sync_finished():
            assert sync_finished

        notify.side_effect = verify_sync_finished
        await asyncio.gather(bot.on_ready(), bot.on_ready())

    with caplog.at_level(logging.INFO, logger="bot.startup"):
        asyncio.run(simulate_ready())

    bot.tree.sync.assert_awaited_once()
    sync_panel.assert_called_once_with(bot)
    sync_guilds.assert_called_once_with(bot)
    post_webhook.assert_awaited_once()
    rotation.start.assert_called_once()
    assert notify.call_count == int(discord_synced and rotation_running)
    summaries = [message for message in caplog.messages if message.startswith("Итог запуска")]
    assert len(summaries) == 1
    assert summary in summaries[0]


@pytest.mark.parametrize(
    ("token", "request_error", "expected"),
    [
        ("test", None, PanelSyncResult.SUCCESS),
        (None, None, PanelSyncResult.SKIPPED),
        ("test", requests.HTTPError("HTTP 503"), PanelSyncResult.FAILED),
    ],
)
def test_panel_sync_reports_http_outcome(monkeypatch, token, request_error, expected):
    monkeypatch.setattr(api_sync, "load_bootstrap_settings", lambda: SimpleNamespace(panel_api_token=token))
    response = Mock(raise_for_status=Mock(side_effect=request_error), json=Mock(return_value={"total": 0}))
    post = Mock(return_value=response)
    monkeypatch.setattr(api_sync.requests, "post", post)

    assert api_sync.sync_catalog_to_panel("https://example.com/api", []) is expected
    assert post.called == bool(token)


def test_art_edit_reads_prompt_from_serialized_message():
    async def click_after_restart():
        prompt = "First line\nSecond line"
        card = discord.ui.LayoutView().add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(prompt, id=101),
                discord.ui.ActionRow(discord.ui.Button(custom_id="primate:art:edit", label="Изменить промпт")),
            )
        )
        interaction = SimpleNamespace(
            message=SimpleNamespace(
                flags=SimpleNamespace(components_v2=True),
                components=[discord.components.Container(component, Mock()) for component in card.to_components()],
            ),
            data={},
            response=SimpleNamespace(send_modal=AsyncMock()),
        )
        custom_id = "primate:art:edit"
        match = ArtAction.__discord_ui_compiled_template__.fullmatch(custom_id)

        await ViewStore(Mock()).schedule_dynamic_item_call(discord.ComponentType.button.value, ArtAction, interaction, custom_id, match)

        modal = interaction.response.send_modal.await_args.args[0]
        assert modal.prompt.default == prompt

    asyncio.run(click_after_restart())


def test_art_prompt_is_private_and_actions_survive_restart(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'art.db'}")
    ArtPrompt.__table__.create(engine)

    @contextmanager
    def get_test_session():
        with Session(engine) as session, session.begin():
            yield session

    monkeypatch.setattr(views, "get_session", get_test_session)
    monkeypatch.setattr(views, "generate_and_save_image", AsyncMock(return_value=("https://example.com/image.jpeg", b"image")))

    async def exercise():
        prompt = "A private prompt\nSecond line @everyone"
        command = SimpleNamespace(
            user=SimpleNamespace(id=42, name="art-test"),
            client=SimpleNamespace(),
            response=SimpleNamespace(defer=AsyncMock(), is_done=Mock(return_value=True)),
            edit_original_response=AsyncMock(),
            filesize_limit=100,
        )
        await views.render_art(command, prompt)

        payload = command.edit_original_response.await_args.kwargs["view"].to_components()
        assert "A private prompt" not in str(payload)
        message = SimpleNamespace(
            flags=SimpleNamespace(components_v2=True),
            components=[discord.components.Container(component, Mock()) for component in payload],
        )
        regenerated = AsyncMock()
        monkeypatch.setattr(views, "render_art", regenerated)

        clicks = {}
        for action in ("show", "edit", "retry"):
            custom_id = next(
                button.custom_id
                for button in discord.ui.LayoutView.from_message(message).walk_children()
                if isinstance(button, discord.ui.Button) and (button.custom_id or "").startswith(f"primate:art:{action}:")
            )
            match = ArtAction.__discord_ui_compiled_template__.fullmatch(custom_id)
            interaction = SimpleNamespace(
                message=message,
                data={},
                response=SimpleNamespace(send_message=AsyncMock(), send_modal=AsyncMock()),
            )
            await ViewStore(Mock()).schedule_dynamic_item_call(discord.ComponentType.button.value, ArtAction, interaction, custom_id, match)
            clicks[action] = interaction

        shown = clicks["show"].response.send_message.await_args
        assert shown.args == (prompt,)
        assert shown.kwargs["ephemeral"] is True
        assert not shown.kwargs["allowed_mentions"].everyone
        assert clicks["edit"].response.send_modal.await_args.args[0].prompt.default == prompt
        regenerated.assert_awaited_once_with(clicks["retry"], prompt)

    try:
        asyncio.run(exercise())
    finally:
        engine.dispose()


def test_gpt_waits_for_http_without_blocking_discord(monkeypatch):
    settings = SimpleNamespace(yandex_api_key="local-test-key", yandex_folder_id="test-folder")
    monkeypatch.setattr(yandex_gpt, "load_bootstrap_settings", lambda: settings)
    monkeypatch.setattr(yandex_gpt, "get_global_config_cache", lambda: None)

    async def exercise():
        request_received = asyncio.Event()
        respond = asyncio.Event()

        async def completion(request):
            assert (await request.json())["messages"][-1]["text"] == "Ping"
            request_received.set()
            await respond.wait()
            return web.json_response({"result": {"alternatives": [{"message": {"text": "Pong"}}]}})

        app = web.Application()
        app.router.add_post("/completion", completion)
        original_post = ClientSession.post
        async with TestServer(app) as server:
            def post(session, url, **kwargs):
                return original_post(session, server.make_url("/completion"), **kwargs)

            monkeypatch.setattr(ClientSession, "post", post)
            answer = asyncio.create_task(yandex_gpt.yandexgpt("Ping"))
            try:
                await asyncio.wait_for(request_received.wait(), timeout=2)
                assert not answer.done()
            finally:
                respond.set()
                assert await answer == "Pong"

    asyncio.run(exercise())
