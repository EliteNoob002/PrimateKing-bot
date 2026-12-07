"""Хранение промптов для карточек GPT Art."""

import sqlalchemy as sa
from alembic import op

revision = "008_create_art_prompts"
down_revision = "007_align_panel_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bot_art_prompts",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("prompt", sa.Text(), nullable=False),
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_table("bot_art_prompts")
