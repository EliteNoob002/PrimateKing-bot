"""Владельцы и время жизни временных голосовых комнат."""

import sqlalchemy as sa
from alembic import context, op

revision = "010_add_voice_rooms"
down_revision = "009_add_member_profiles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not context.is_offline_mode() and sa.inspect(op.get_bind()).has_table("bot_voice_rooms"):
        return
    op.create_table(
        "bot_voice_rooms",
        sa.Column("channel_id", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("guild_id", sa.BigInteger, nullable=False),
        sa.Column("owner_id", sa.BigInteger, nullable=False),
        sa.Column("empty_until_ms", sa.BigInteger),
    )
    op.create_index("ix_bot_voice_rooms_owner", "bot_voice_rooms", ["guild_id", "owner_id"])


def downgrade() -> None:
    op.drop_table("bot_voice_rooms")
