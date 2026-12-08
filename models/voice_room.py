"""Активные голосовые комнаты и журнал действий."""

from sqlalchemy import JSON, BigInteger, Column, Index, String

from utils.database import Base


class VoiceRoom(Base):
    __tablename__ = "bot_voice_rooms"
    __table_args__ = (Index("ix_bot_voice_rooms_owner", "guild_id", "owner_id"),)

    channel_id = Column(BigInteger, primary_key=True, autoincrement=False)
    guild_id = Column(BigInteger, nullable=False)
    owner_id = Column(BigInteger, nullable=False)
    empty_until_ms = Column(BigInteger)


class VoiceRoomEvent(Base):
    __tablename__ = "bot_voice_room_events"
    __table_args__ = (
        Index("ix_bot_voice_room_events_channel_time", "channel_id", "occurred_ms"),
        Index("ix_bot_voice_room_events_guild_time", "guild_id", "occurred_ms"),
        Index("ix_bot_voice_room_events_pending", "guild_id", "action", "channel_id"),
    )

    id = Column(String(32), primary_key=True)
    guild_id = Column(BigInteger, nullable=False)
    channel_id = Column(BigInteger)
    action = Column(String(32), nullable=False)
    occurred_ms = Column(BigInteger, nullable=False)
    actor_id = Column(BigInteger)
    target_id = Column(BigInteger)
    details = Column(JSON, nullable=False)
