"""Permission-filtered choices without loading complete resource definitions."""
import uuid
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from radd.choices import ChoiceRead
from radd.db import ilike_term
from radd.modules.auth import authz
from radd.modules.auth.models import User
from .models import Release
from .ordering import newest_first


async def list_options(session: AsyncSession, actor: User, *, q: str = "", limit: int = 50,
                       offset: int = 0, value: str | None = None,
                       project_id: uuid.UUID | None = None) -> tuple[list[ChoiceRead], int]:
    readable = await authz.readable_projects(session, actor)
    query = select(Release.version).distinct().where(Release.project_id.in_(readable))
    if project_id is not None:
        query = query.where(Release.project_id == project_id)
    if value is not None:
        query = query.where(Release.version == value)
    if q.strip():
        query = query.where(Release.version.ilike(ilike_term(q.strip())))
    # Paged here, not by `choices.page`: only `newest_first` knows version order (RADD-1586).
    versions = newest_first(await session.scalars(query), lambda version: version)
    return [ChoiceRead(value=v, label=v) for v in versions[offset : offset + limit]], len(versions)
