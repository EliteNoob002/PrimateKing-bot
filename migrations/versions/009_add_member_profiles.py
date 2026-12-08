"""Титулы и история совместного времени в голосовых каналах."""

import sqlalchemy as sa
from alembic import context, op

revision = "009_add_member_profiles"
down_revision = "008_create_art_prompts"
branch_labels = None
depends_on = None


def _exists(name):
    return not context.is_offline_mode() and sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if not _exists("bot_profile_titles"):
        op.create_table(
            "bot_profile_titles",
            sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
            sa.Column("guild_id", sa.BigInteger, nullable=False),
            sa.Column("user_id", sa.BigInteger, nullable=False),
            sa.Column("title", sa.String(48), nullable=False),
            sa.Column("reason", sa.String(150), nullable=False),
            sa.Column("granted_by", sa.BigInteger, nullable=False),
            sa.Column("granted_at", sa.DateTime, nullable=False),
            sa.Column("revoked_by", sa.BigInteger),
            sa.Column("revoked_at", sa.DateTime),
        )
        op.create_index("ix_bot_profile_titles_member", "bot_profile_titles", ["guild_id", "user_id", "revoked_at"])
    op.create_table(
        "bot_profile_title_selections",
        sa.Column("guild_id", sa.BigInteger, primary_key=True),
        sa.Column("user_id", sa.BigInteger, primary_key=True),
        sa.Column("title_id", sa.Integer, nullable=False),
        if_not_exists=True,
    )
    if not _exists("bot_voice_sessions"):
        op.create_table(
            "bot_voice_sessions",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("guild_id", sa.BigInteger, nullable=False),
            sa.Column("user_id", sa.BigInteger, nullable=False),
            sa.Column("channel_id", sa.BigInteger, nullable=False),
            sa.Column("started_ms", sa.BigInteger, nullable=False),
            sa.Column("ended_ms", sa.BigInteger, nullable=False),
        )
        op.create_index("ix_bot_voice_sessions_member", "bot_voice_sessions", ["guild_id", "user_id", "ended_ms"])
        op.create_index("ix_bot_voice_sessions_channel", "bot_voice_sessions", ["guild_id", "channel_id", "ended_ms"])


def downgrade() -> None:
    op.drop_table("bot_voice_sessions")
    op.drop_table("bot_profile_title_selections")
    op.drop_table("bot_profile_titles")
