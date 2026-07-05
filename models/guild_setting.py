"""Реестр Discord-серверов (guild) в общей БД с web-панелью."""

from sqlalchemy import BigInteger, Column, DateTime, String, func

from utils.database import Base


class GuildSetting(Base):
    __tablename__ = "bot_guild_settings"

    guild_id = Column(BigInteger, primary_key=True)
    guild_name = Column(String(255), nullable=True, comment="Название Discord-сервера")
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())
    updated_by = Column(String(128), nullable=True)
