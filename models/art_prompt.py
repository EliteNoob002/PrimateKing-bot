"""Промпты для кнопок на карточках GPT Art."""

from sqlalchemy import Column, String, Text

from utils.database import Base


class ArtPrompt(Base):
    __tablename__ = "bot_art_prompts"

    id = Column(String(32), primary_key=True)
    prompt = Column(Text, nullable=False)
