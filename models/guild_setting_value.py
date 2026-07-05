"""Значения guild-настроек (EAV, схема — web-панель migration 005)."""

from sqlalchemy import JSON, BigInteger, Column, DateTime, ForeignKey, String, func

from utils.database import Base


class GuildSettingValue(Base):
    __tablename__ = "bot_guild_setting_values"

    guild_id = Column(BigInteger, ForeignKey("bot_guild_settings.guild_id", ondelete="CASCADE"), primary_key=True)
    setting_key = Column(String(128), primary_key=True)
    value_json = Column(JSON, nullable=True)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())
    updated_by = Column(String(128), nullable=True)
