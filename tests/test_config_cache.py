"""ConfigCache unit tests."""

import time
from unittest.mock import MagicMock, patch

from services.config_cache import DEFAULT_BOT_SETTINGS, DEFAULT_PREFIX, ConfigCache, GuildRuntimeSettings


def _mock_setting_definition_query(guild_defs=None, global_defs=None):
    guild_defs = guild_defs or []
    global_defs = global_defs or []
    state = {"idx": 0}

    def filter_impl(*_args, **_kwargs):
        fq = MagicMock()
        idx = state["idx"]
        state["idx"] += 1
        fq.order_by.return_value.all.return_value = guild_defs if idx == 0 else global_defs
        return fq

    q = MagicMock()
    q.filter.side_effect = filter_impl
    return q


def test_defaults_when_db_empty():
    cache = ConfigCache(ttl_seconds=3600)
    with patch("services.config_cache.get_session") as mock_session:
        session = MagicMock()
        session.query.return_value.all.return_value = []
        mock_session.return_value.__enter__.return_value = session
        cache.reload()

    assert cache.get_prefix(123) == DEFAULT_PREFIX
    assert cache.is_command_enabled(123, "slash", "help") is True
    assert cache.get_bot_setting("time_sleep") == DEFAULT_BOT_SETTINGS["time_sleep"]


def test_guild_settings_from_eav_rows():
    cache = ConfigCache(ttl_seconds=3600)

    class GuildRow:
        guild_id = 123

    class PrefixValue:
        guild_id = 123
        setting_key = "prefix"
        value_json = "!"

    class LogChannelValue:
        guild_id = 123
        setting_key = "log_channel_id"
        value_json = 987654321012345678

    class RotationEnabledValue:
        guild_id = 123
        setting_key = "status_rotation_enabled"
        value_json = False

    class RotationIntervalValue:
        guild_id = 123
        setting_key = "status_rotation_interval"
        value_json = 120

    class PrefixDefinition:
        setting_key = "prefix"
        default_json = "$"
        sort_order = 0

    class LogDefinition:
        setting_key = "log_channel_id"
        default_json = None
        sort_order = 4

    class RotationEnabledDefinition:
        setting_key = "status_rotation_enabled"
        default_json = True
        sort_order = 2

    class RotationIntervalDefinition:
        setting_key = "status_rotation_interval"
        default_json = 60
        sort_order = 3

    with patch("services.config_cache.get_session") as mock_session:
        session = MagicMock()
        setting_def_q = _mock_setting_definition_query(
            guild_defs=[
                PrefixDefinition(),
                RotationEnabledDefinition(),
                RotationIntervalDefinition(),
                LogDefinition(),
            ],
        )

        def query_side(model):
            q = MagicMock()
            name = model.__name__
            if name == "GuildSetting":
                q.all.return_value = [GuildRow()]
            elif name == "GuildSettingValue":
                q.all.return_value = [
                    PrefixValue(),
                    LogChannelValue(),
                    RotationEnabledValue(),
                    RotationIntervalValue(),
                ]
            elif name == "SettingDefinition":
                return setting_def_q
            else:
                q.all.return_value = []
            return q

        session.query.side_effect = query_side
        mock_session.return_value.__enter__.return_value = session
        cache.reload()

    assert cache.get_prefix(123) == "!"
    assert cache.get_log_channel_id(123) == 987654321012345678
    settings = cache.get_guild_settings(123)
    assert settings.status_rotation_enabled is False
    assert settings.status_rotation_interval == 120


def test_guild_settings_use_definition_defaults_without_value_rows():
    cache = ConfigCache(ttl_seconds=3600)

    class GuildRow:
        guild_id = 456

    class PrefixDefinition:
        setting_key = "prefix"
        default_json = "#"
        sort_order = 0

    with patch("services.config_cache.get_session") as mock_session:
        session = MagicMock()
        setting_def_q = _mock_setting_definition_query(guild_defs=[PrefixDefinition()])

        def query_side(model):
            q = MagicMock()
            name = model.__name__
            if name == "GuildSetting":
                q.all.return_value = [GuildRow()]
            elif name == "SettingDefinition":
                return setting_def_q
            else:
                q.all.return_value = []
            return q

        session.query.side_effect = query_side
        mock_session.return_value.__enter__.return_value = session
        cache.reload()

    assert cache.get_prefix(456) == "#"


def test_bot_settings_from_key_value_rows():
    cache = ConfigCache(ttl_seconds=3600)

    class BotRow:
        setting_key = "time_sleep"
        value_json = 42

    class GifRow:
        setting_key = "gif_urls"
        value_json = ["https://example.com/a.gif"]

    with patch("services.config_cache.get_session") as mock_session:
        session = MagicMock()

        def query_side(model):
            q = MagicMock()
            if model.__name__ == "BotSetting":
                q.all.return_value = [BotRow(), GifRow()]
            else:
                q.all.return_value = []
            return q

        session.query.side_effect = query_side
        mock_session.return_value.__enter__.return_value = session
        cache.reload()

    assert cache.get_bot_setting("time_sleep") == 42
    assert cache.get_bot_setting("gif_urls") == ["https://example.com/a.gif"]


def test_reload_keeps_stale_on_error():
    cache = ConfigCache(ttl_seconds=3600)
    with patch("services.config_cache.get_session") as mock_session:
        session = MagicMock()
        session.query.return_value.all.return_value = []
        mock_session.return_value.__enter__.return_value = session
        cache.reload()
        cache._config.bot_settings["time_sleep"] = 99

        mock_session.return_value.__enter__.side_effect = RuntimeError("db down")
        cache.reload()

    assert cache.get_bot_setting("time_sleep") == 99
    assert cache.last_error == "db down"


def test_command_precedence_global_over_default():
    cache = ConfigCache(ttl_seconds=3600)

    class Row:
        guild_id = None
        command_type = "slash"
        command_name = "ping"
        enabled = False

    with patch("services.config_cache.get_session") as mock_session:
        session = MagicMock()

        def query_side(model):
            q = MagicMock()
            if model.__name__ == "CommandSetting":
                q.all.return_value = [Row()]
            else:
                q.all.return_value = []
            return q

        session.query.side_effect = query_side
        mock_session.return_value.__enter__.return_value = session
        cache.reload()

    assert cache.is_command_enabled(1, "slash", "ping") is False


def test_log_channel_falls_back_to_global_deleted_messages_channel():
    cache = ConfigCache(ttl_seconds=3600)
    cache._config.bot_settings["deleted_messages_channel"] = "1396859532222660789"
    cache._loaded_at = time.monotonic()

    assert cache.get_log_channel_id(233580378240188416) == 1396859532222660789


def test_log_channel_prefers_guild_over_global():
    cache = ConfigCache(ttl_seconds=3600)
    cache._config.guild_settings[123] = GuildRuntimeSettings(log_channel_id=111)
    cache._config.bot_settings["deleted_messages_channel"] = "222"
    cache._loaded_at = time.monotonic()

    assert cache.get_log_channel_id(123) == 111


def test_global_setting_uses_definition_default_without_bot_settings_row():
    cache = ConfigCache(ttl_seconds=3600)

    class DeletedMessagesDefinition:
        setting_key = "deleted_messages_channel"
        default_json = "1396859532222660789"
        sort_order = 0

    with patch("services.config_cache.get_session") as mock_session:
        session = MagicMock()
        setting_def_q = _mock_setting_definition_query(global_defs=[DeletedMessagesDefinition()])

        def query_side(model):
            q = MagicMock()
            if model.__name__ == "SettingDefinition":
                return setting_def_q
            q.all.return_value = []
            return q

        session.query.side_effect = query_side
        mock_session.return_value.__enter__.return_value = session
        cache.reload()

    assert cache.get_bot_setting("deleted_messages_channel") == "1396859532222660789"
    assert cache.get_log_channel_id(233580378240188416) == 1396859532222660789
