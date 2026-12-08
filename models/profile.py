"""Хранение титулов и истории голосовых подключений."""

from sqlalchemy import BigInteger, Column, DateTime, Index, Integer, String

from utils.database import Base


class ProfileTitle(Base):
    __tablename__ = "bot_profile_titles"
    __table_args__ = (Index("ix_bot_profile_titles_member", "guild_id", "user_id", "revoked_at"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(BigInteger, nullable=False)
    user_id = Column(BigInteger, nullable=False)
    title = Column(String(48), nullable=False)
    reason = Column(String(150), nullable=False)
    granted_by = Column(BigInteger, nullable=False)
    granted_at = Column(DateTime, nullable=False)
    revoked_by = Column(BigInteger)
    revoked_at = Column(DateTime)


class ProfileTitleSelection(Base):
    __tablename__ = "bot_profile_title_selections"

    guild_id = Column(BigInteger, primary_key=True)
    user_id = Column(BigInteger, primary_key=True)
    title_id = Column(Integer, nullable=False)


class VoiceSession(Base):
    __tablename__ = "bot_voice_sessions"
    __table_args__ = (
        Index("ix_bot_voice_sessions_member", "guild_id", "user_id", "ended_ms"),
        Index("ix_bot_voice_sessions_channel", "guild_id", "channel_id", "ended_ms"),
    )

    id = Column(String(32), primary_key=True)
    guild_id = Column(BigInteger, nullable=False)
    user_id = Column(BigInteger, nullable=False)
    channel_id = Column(BigInteger, nullable=False)
    started_ms = Column(BigInteger, nullable=False)
    ended_ms = Column(BigInteger, nullable=False)
