import uuid
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from radd.exceptions import ConflictError, NotFoundError
from radd.kernel import changes
from radd.modules.events import service as events
from radd.modules.projects import service as projects_service

from .options import list_options as list_options
from .models import Release
from .ordering import newest_first
from .schemas import ReleaseCreate, ReleaseUpdate
from .types import ReleaseEntity, ReleaseEvent, ReleaseStatus
from radd.clock import utcnow



async def create_release(
    session: AsyncSession, data: ReleaseCreate, actor_id: uuid.UUID | None = None
) -> Release:
    await projects_service.get_project(session, data.project_id)
    if await resolve_release(session, data.project_id, data.version) is not None:
        raise ConflictError(ReleaseEntity.RELEASE, data.version)
    release = Release(
        project_id=data.project_id,
        name=data.name,
        version=data.version,
        status=data.status.value,
        released_at=utcnow() if data.status is ReleaseStatus.RELEASED else None,
        description=data.description,
    )
    session.add(release)
    await session.flush()
    await _emit(session, ReleaseEvent.CREATED, release, actor_id)
    return release


async def update_release(
    session: AsyncSession,
    release_id: uuid.UUID,
    data: ReleaseUpdate,
    actor_id: uuid.UUID | None = None,
) -> Release:
    release = await get_release(session, release_id)
    before = changes.snapshot(release, ("name", "version", "description", "status"))
    if data.name is not None:
        release.name = data.name
    if data.version is not None and data.version != release.version:
        clash = await resolve_release(session, release.project_id, data.version)
        if clash is not None and clash.id != release.id:
            raise ConflictError(ReleaseEntity.RELEASE, data.version)
        release.version = data.version
    if data.description is not None:
        release.description = data.description
    if data.status is not None and data.status.value != release.status:
        if data.status is ReleaseStatus.RELEASED:
            release.released_at = release.released_at or utcnow()
        else:  # back to planned: drop the timestamp so a later re-release re-stamps
            release.released_at = None
        release.status = data.status.value
    await session.flush()
    await _emit(
        session, ReleaseEvent.UPDATED, release, actor_id, changes.diff_object(release, before)
    )
    return release


async def delete_release(
    session: AsyncSession, release_id: uuid.UUID, actor_id: uuid.UUID | None = None
) -> None:
    release = await get_release(session, release_id)
    # Items' release_id is nulled by the FK's ON DELETE SET NULL — no manual cleanup.
    await session.delete(release)
    await session.flush()
    await _emit(session, ReleaseEvent.DELETED, release, actor_id)


async def get_release(session: AsyncSession, release_id: uuid.UUID) -> Release:
    release = await session.get(Release, release_id)
    if release is None:
        raise NotFoundError(ReleaseEntity.RELEASE, release_id)
    return release


async def releases_by_ids(
    session: AsyncSession, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, Release]:
    result = await session.execute(select(Release).where(Release.id.in_(set(ids))))
    return {release.id: release for release in result.scalars()}


async def resolve_release(
    session: AsyncSession, project_id: uuid.UUID, version: str
) -> Release | None:
    """Find a release by (project, version), or None — the find-or-none CI helper."""
    return await session.scalar(
        select(Release).where(Release.project_id == project_id, Release.version == version)
    )


def ids_by_versions(versions: list[str]):
    """Select of release ids matching these VERSIONS — the fragment seam the
    items SLQ `release` builtin composes into `WorkItem.release_id IN (…)`."""
    return select(Release.id).where(Release.version.in_(versions))


async def list_releases(session: AsyncSession, project_id: uuid.UUID) -> list[Release]:
    """A project's releases, newest version first (RADD-1586)."""
    result = await session.scalars(select(Release).where(Release.project_id == project_id))
    return newest_first(result, lambda release: release.version)


async def _emit(
    session: AsyncSession,
    event_type: ReleaseEvent,
    release: Release,
    actor_id: uuid.UUID | None,
    diff: list[dict] | None = None,
) -> None:
    await events.emit(
        session,
        event_type=event_type,
        entity_type=ReleaseEntity.RELEASE,
        entity_id=release.id,
        actor_id=actor_id,
        payload={"version": release.version, "name": release.name, "status": release.status},
        subjects={"project": release.project_id},
        changes=diff,
    )


async def release_ref(session: AsyncSession, release_id) -> dict | None:
    """The canonical `{id, version, name, status}` for a release inside an event
    payload (RADD-1320)."""
    release = await session.get(Release, release_id)
    if release is None:
        return None
    return {"id": str(release.id), "version": release.version, "name": release.name, "status": release.status}
