"""Создаёт таблицу счётчиков, которую раньше проверял код запуска бота."""

import sqlalchemy as sa
from alembic import op

revision = "012_create_legacy_user_table"
down_revision = "011_add_voice_room_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user",
        sa.Column("id", sa.BigInteger, primary_key=True, comment="Discord ID пользователя"),
        sa.Column("name", sa.String(255), nullable=False, comment="Имя пользователя"),
        sa.Column("count", sa.Integer, nullable=False, comment="Счётчик"),
        sa.Column("admin", sa.String(10), nullable=False, comment="Флаг администратора"),
        if_not_exists=True,
    )


def downgrade() -> None:
    # Таблица могла существовать до Alembic и содержать накопленную статистику.
    pass
