"""Хранение выданных титулов и чтение данных профиля."""

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.dialects.mysql import insert as mysql_insert

from models.profile import ProfileTitle, ProfileTitleSelection
from models.user import User
from utils.database import get_session


@dataclass(frozen=True)
class Title:
    id: int
    title: str
    reason: str


def _active_titles(guild_id: int, user_id: int):
    return (
        select(ProfileTitle)
        .where(ProfileTitle.guild_id == guild_id, ProfileTitle.user_id == user_id, ProfileTitle.revoked_at.is_(None))
        .order_by(ProfileTitle.id.desc())
    )


def read_titles(guild_id: int, user_id: int) -> tuple[list[Title], int | None]:
    with get_session() as session:
        titles = [Title(row.id, row.title, row.reason) for row in session.scalars(_active_titles(guild_id, user_id))]
        selection = session.get(ProfileTitleSelection, (guild_id, user_id))
        selected_id = selection.title_id if selection and any(title.id == selection.title_id for title in titles) else None
        return titles, selected_id or (titles[0].id if titles else None)


def read_profile(guild_id: int, user_id: int) -> tuple[int, str | None]:
    with get_session() as session:
        count = session.scalar(select(User.count).where(User.id == user_id)) or 0
        selection = session.get(ProfileTitleSelection, (guild_id, user_id))
        query = _active_titles(guild_id, user_id)
        if selection:
            title = session.scalar(query.where(ProfileTitle.id == selection.title_id))
            if title:
                return count, title.title
        title = session.scalar(query.limit(1))
        return count, title.title if title else None


def grant_title(guild_id: int, user_id: int, author_id: int, title: str, reason: str) -> int:
    with get_session() as session:
        row = ProfileTitle(
            guild_id=guild_id,
            user_id=user_id,
            title=title,
            reason=reason,
            granted_at=datetime.now(timezone.utc).replace(tzinfo=None),
            granted_by=author_id,
        )
        session.add(row)
        session.flush()
        return row.id


def revoke_title(guild_id: int, user_id: int, title_id: int, author_id: int) -> bool:
    with get_session() as session:
        row = session.scalar(_active_titles(guild_id, user_id).where(ProfileTitle.id == title_id).with_for_update())
        if not row:
            return False
        row.revoked_at = datetime.now(timezone.utc).replace(tzinfo=None)
        row.revoked_by = author_id
        return True


def select_title(guild_id: int, user_id: int, title_id: int) -> bool:
    with get_session() as session:
        title = session.scalar(_active_titles(guild_id, user_id).where(ProfileTitle.id == title_id).with_for_update())
        if not title:
            return False
        if session.get_bind().dialect.name in {"mysql", "mariadb"}:
            # Выбор администратора и участника может одновременно создать одну и ту же запись.
            statement = mysql_insert(ProfileTitleSelection).values(guild_id=guild_id, user_id=user_id, title_id=title_id)
            session.execute(statement.on_duplicate_key_update(title_id=title_id))
            return True
        selection = session.get(ProfileTitleSelection, (guild_id, user_id), with_for_update=True)
        if selection:
            selection.title_id = title_id
        else:
            session.add(ProfileTitleSelection(guild_id=guild_id, user_id=user_id, title_id=title_id))
        return True
