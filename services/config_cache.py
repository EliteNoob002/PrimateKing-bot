"""Кэш runtime-настроек из MySQL (схема PrimateKing-web migration 005)."""

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from models.bot_setting import BotSetting
from models.command_setting import CommandSetting
from models.function_setting import FunctionSetting
from models.guild_setting import GuildSetting
from models.guild_setting_value import GuildSettingValue
from models.setting_definition import SettingDefinition
from utils.database import get_session

logger = logging.getLogger(__name__)

DEFAULT_PREFIX = "$"

# Fallback, если bot_setting_definitions ещё не засеяны панелью (LEGACY_GUILD_FIELD_CATALOG).
GUILD_SETTING_DEFAULTS: dict[str, Any] = {
    "prefix": "$",
    "language": "ru",
    "status_rotation_enabled": True,
    "status_rotation_interval": 60,
    "log_channel_id": None,
}

DEFAULT_BOT_SETTINGS: dict[str, Any] = {
    "time_sleep": 5,
    "status_playing": ["очко", "мафию", "экивоки", "дурака", "покер"],
    "status_watching": ["как Артём дрочит на самокаты", "как Артём бухает"],
    "status_listening": [
        "ахуенные истории от Артёма",
        "псевдоахуенные истории от Артёма",
        "как Артём любит деньги",
    ],
    "gif_urls": [],
    "pancake_url": [],
    "api_tokens": 500,
}

# Глобальные ключи канала логов (панель: guild log_channel_id или global deleted_messages_channel).
GLOBAL_LOG_CHANNEL_KEYS = ("log_channel_id", "deleted_messages_channel")

_global_cache: "ConfigCache | None" = None


def set_global_config_cache(cache: "ConfigCache") -> None:
    global _global_cache
    _global_cache = cache


def get_global_config_cache() -> "ConfigCache | None":
    return _global_cache


def _coerce_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _guild_settings_from_data(data: Any) -> "GuildRuntimeSettings":
    payload = data if isinstance(data, dict) else {}
    return GuildRuntimeSettings(
        prefix=str(payload.get("prefix") or DEFAULT_PREFIX),
        language=str(payload.get("language") or "ru"),
        log_channel_id=_coerce_int(payload.get("log_channel_id")),
        status_rotation_enabled=bool(payload.get("status_rotation_enabled", True)),
        status_rotation_interval=int(payload.get("status_rotation_interval") or 60),
    )


def _guild_definition_defaults(definition_rows: list[SettingDefinition]) -> dict[str, Any]:
    if definition_rows:
        return {row.setting_key: row.default_json for row in definition_rows}
    return dict(GUILD_SETTING_DEFAULTS)


def _guild_values_by_guild(value_rows: list[GuildSettingValue]) -> dict[int, dict[str, Any]]:
    result: dict[int, dict[str, Any]] = {}
    for row in value_rows:
        result.setdefault(row.guild_id, {})[row.setting_key] = row.value_json
    return result


def _resolve_guild_data(
    definition_defaults: dict[str, Any],
    stored_values: dict[str, Any],
) -> dict[str, Any]:
    data = dict(definition_defaults)
    data.update(stored_values)
    return data


def _bot_settings_from_rows(
    rows: list[BotSetting],
    global_definition_rows: list[SettingDefinition],
) -> dict[str, Any]:
    bot_settings = dict(DEFAULT_BOT_SETTINGS)
    stored = {row.setting_key: row.value_json for row in rows}
    seen: set[str] = set()

    for definition in global_definition_rows:
        key = definition.setting_key
        seen.add(key)
        bot_settings[key] = stored.get(key, definition.default_json)

    for key, value in stored.items():
        if key not in seen:
            bot_settings[key] = value

    return bot_settings


@dataclass
class GuildRuntimeSettings:
    prefix: str = DEFAULT_PREFIX
    language: str = "ru"
    log_channel_id: int | None = None
    status_rotation_enabled: bool = True
    status_rotation_interval: int = 60


@dataclass
class RuntimeConfig:
    guild_settings: dict[int, GuildRuntimeSettings] = field(default_factory=dict)
    guild_prefixes: dict[int, str] = field(default_factory=dict)
    command_enabled: dict[str, bool] = field(default_factory=dict)
    function_enabled: dict[str, bool] = field(default_factory=dict)
    bot_settings: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_BOT_SETTINGS))


class ConfigCache:
    def __init__(self, ttl_seconds: int = 10):
        self.ttl_seconds = ttl_seconds
        self._config = RuntimeConfig()
        self._loaded_at = 0.0
        self.last_loaded_at: datetime | None = None
        self.last_error: str | None = None
        self.reload_count = 0

    def get_config(self) -> RuntimeConfig:
        now = time.monotonic()
        if now - self._loaded_at > self.ttl_seconds:
            self.reload()
        return self._config

    def reload(self) -> None:
        try:
            with get_session() as session:
                guild_rows = session.query(GuildSetting).all()
                guild_value_rows = session.query(GuildSettingValue).all()
                guild_definition_rows = (
                    session.query(SettingDefinition).filter(SettingDefinition.scope == "guild").order_by(SettingDefinition.sort_order).all()
                )
                global_definition_rows = (
                    session.query(SettingDefinition)
                    .filter(SettingDefinition.scope == "global")
                    .order_by(SettingDefinition.sort_order)
                    .all()
                )
                command_rows = session.query(CommandSetting).all()
                function_rows = session.query(FunctionSetting).all()
                bot_rows = session.query(BotSetting).all()

                definition_defaults = _guild_definition_defaults(guild_definition_rows)
                values_by_guild = _guild_values_by_guild(guild_value_rows)

                guild_settings: dict[int, GuildRuntimeSettings] = {}
                guild_prefixes = {}
                all_guild_ids = {row.guild_id for row in guild_rows} | set(values_by_guild.keys())
                for guild_id in all_guild_ids:
                    stored = values_by_guild.get(guild_id, {})
                    data = _resolve_guild_data(definition_defaults, stored)
                    runtime = _guild_settings_from_data(data)
                    guild_settings[guild_id] = runtime
                    guild_prefixes[guild_id] = runtime.prefix

                command_enabled = {
                    self._make_command_key(row.guild_id, row.command_type, row.command_name): row.enabled for row in command_rows
                }
                function_enabled = {self._make_function_key(row.guild_id, row.function_name): row.enabled for row in function_rows}

                bot_settings = _bot_settings_from_rows(bot_rows, global_definition_rows)

            self._config = RuntimeConfig(
                guild_settings=guild_settings,
                guild_prefixes=guild_prefixes,
                command_enabled=command_enabled,
                function_enabled=function_enabled,
                bot_settings=bot_settings,
            )
            self._loaded_at = time.monotonic()
            self.last_loaded_at = datetime.now(timezone.utc)
            self.last_error = None
            self.reload_count += 1
            logger.debug("ConfigCache: перезагрузка успешна (count=%s)", self.reload_count)
        except Exception as exc:
            self.last_error = str(exc)
            logger.exception("ConfigCache: не удалось перезагрузить, используется предыдущая конфигурация")
            if self._loaded_at == 0.0:
                self._loaded_at = time.monotonic()

    def get_guild_settings(self, guild_id: int | None) -> GuildRuntimeSettings:
        config = self.get_config()
        if guild_id is None:
            return GuildRuntimeSettings()
        return config.guild_settings.get(guild_id, GuildRuntimeSettings(prefix=config.guild_prefixes.get(guild_id, DEFAULT_PREFIX)))

    def get_prefix(self, guild_id: int | None) -> str:
        return self.get_guild_settings(guild_id).prefix

    def get_log_channel_id(self, guild_id: int | None) -> int | None:
        guild_value = self.get_guild_settings(guild_id).log_channel_id
        if guild_value is not None:
            return guild_value

        config = self.get_config()
        for key in GLOBAL_LOG_CHANNEL_KEYS:
            value = _coerce_int(config.bot_settings.get(key))
            if value is not None:
                return value
        return None

    def get_bot_setting(self, key: str, default: Any = None) -> Any:
        config = self.get_config()
        if key in config.bot_settings:
            return config.bot_settings[key]
        return DEFAULT_BOT_SETTINGS.get(key, default)

    def is_command_enabled(
        self,
        guild_id: int | None,
        command_type: str,
        command_name: str,
    ) -> bool:
        config = self.get_config()
        guild_key = self._make_command_key(guild_id, command_type, command_name)
        global_key = self._make_command_key(None, command_type, command_name)

        if guild_key in config.command_enabled:
            return config.command_enabled[guild_key]
        if global_key in config.command_enabled:
            return config.command_enabled[global_key]
        return True

    def is_function_enabled(self, guild_id: int | None, function_name: str) -> bool:
        config = self.get_config()
        guild_key = self._make_function_key(guild_id, function_name)
        global_key = self._make_function_key(None, function_name)

        if guild_key in config.function_enabled:
            return config.function_enabled[guild_key]
        if global_key in config.function_enabled:
            return config.function_enabled[global_key]
        return True

    def status(self) -> dict[str, Any]:
        return {
            "last_loaded_at": self.last_loaded_at.isoformat() if self.last_loaded_at else None,
            "last_error": self.last_error,
            "reload_count": self.reload_count,
        }

    @staticmethod
    def _make_command_key(guild_id: int | None, command_type: str, command_name: str) -> str:
        return f"{guild_id if guild_id is not None else 'global'}:{command_type}:{command_name}"

    @staticmethod
    def _make_function_key(guild_id: int | None, function_name: str) -> str:
        return f"{guild_id if guild_id is not None else 'global'}:{function_name}"
