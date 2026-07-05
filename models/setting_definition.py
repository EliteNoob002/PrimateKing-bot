"""Каталог определений настроек (схема — web-панель migration 005)."""

from sqlalchemy import JSON, Column, DateTime, Integer, String, func

from utils.database import Base


class SettingDefinition(Base):
    __tablename__ = "bot_setting_definitions"

    scope = Column(String(16), primary_key=True)
    setting_key = Column(String(128), primary_key=True)
    type = Column(String(32), nullable=False)
    label = Column(String(255), nullable=False)
    default_json = Column(JSON, nullable=True)
    meta_json = Column(JSON, nullable=True)
    sort_order = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, server_default=func.now())
    created_by = Column(String(128), nullable=True)
