"""Хранение истории и незавершённых запросов на создание комнат."""

import sqlalchemy as sa
from alembic import context, op

revision = "011_add_voice_room_events"
down_revision = "010_add_voice_rooms"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not context.is_offline_mode() and sa.inspect(op.get_bind()).has_table("bot_voice_room_events"):
        return
    op.create_table(
        "bot_voice_room_events",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("guild_id", sa.BigInteger, nullable=False),
        sa.Column("channel_id", sa.BigInteger),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("occurred_ms", sa.BigInteger, nullable=False),
        sa.Column("actor_id", sa.BigInteger),
        sa.Column("target_id", sa.BigInteger),
        sa.Column("details", sa.JSON, nullable=False),
    )
    op.create_index("ix_bot_voice_room_events_channel_time", "bot_voice_room_events", ["channel_id", "occurred_ms"])
    op.create_index("ix_bot_voice_room_events_guild_time", "bot_voice_room_events", ["guild_id", "occurred_ms"])
    op.create_index("ix_bot_voice_room_events_pending", "bot_voice_room_events", ["guild_id", "action", "channel_id"])


def downgrade() -> None:
    op.drop_table("bot_voice_room_events")
