"""007_align_guild_settings_with_panel_schema

Схема bot_guild_settings / bot_guild_setting_values / bot_setting_definitions
управляется web-панелью (PrimateKing-web alembic migration 005).
Миграция бота не изменяет эти таблицы — только фиксирует версию для alembic_version_bot.
"""

from typing import Sequence, Union

revision: str = "007_align_panel_schema"
down_revision: Union[str, None] = "006_add_guild_name"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
