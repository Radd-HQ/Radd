"""In-transaction reactions to a deletion: mail that still routes to a project blocks its
deletion (RADD-1174), and a deleted issue's email copies stay findable (RADD-1048)."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from radd.hooks import hooks
from radd.modules.items.hooks import ItemDeleting, ItemHook
from radd.modules.items.models import WorkItem
from radd.modules.projects.types import Blocker, ProjectDeleting, ProjectHook, ProjectInspection

from . import retention
from .models import MailRule, MailSource

MAIL_SETTINGS_HINT = "Settings → Email"


@hooks.on(ProjectHook.INSPECTING)
async def block_while_mail_routes_here(session: AsyncSession, inspection: ProjectInspection) -> None:
    """Refuse, never degrade. `default_project_id` is `SET NULL`, and a source
    with no default makes `intake.accept` raise on every message — the webhook
    turns that into a 5xx that bounces valid mail. A rule's project is
    `CASCADE`, which would silently reroute its matches to the default. Both
    are one repoint away for the admin, and the blocker names which."""
    project_id = inspection.project.id
    sources = (
        await session.execute(select(MailSource).where(MailSource.default_project_id == project_id))
    ).scalars()
    for source in sources:
        inspection.blockers.append(
            Blocker(
                kind="mail_source",
                id=str(source.id),
                label=f"mail source “{source.name}” ({source.address}) lands here by default",
                hint=MAIL_SETTINGS_HINT,
            )
        )
    rules = (
        await session.execute(
            select(MailRule, MailSource.name)
            .join(MailSource, MailSource.id == MailRule.source_id)
            .where(MailRule.project_id == project_id)
        )
    ).all()
    for rule, source_name in rules:
        inspection.blockers.append(
            Blocker(
                kind="mail_rule",
                id=str(rule.id),
                label=f"mail rule “{rule.name}” on “{source_name}” routes here",
                hint=MAIL_SETTINGS_HINT,
            )
        )


@hooks.on(ItemHook.DELETING)
async def keep_track_of_the_items_copies(session: AsyncSession, deleting: ItemDeleting) -> None:
    await retention.discard(session, [deleting.item.id])


@hooks.on(ProjectHook.DELETING)
async def keep_track_of_the_projects_copies(session: AsyncSession, deleting: ProjectDeleting) -> None:
    await retention.discard(session, select(WorkItem.id).where(WorkItem.project_id == deleting.project.id))
