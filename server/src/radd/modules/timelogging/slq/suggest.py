"""Autocomplete for the worklog dialect. `issue.` completions are delegated to
the item suggester with the prefix spliced out and the offset shifted back, so
anything the item dialect learns is completable here the day it exists."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from radd.modules.auth import authz, service as auth_service
from radd.modules.auth.models import User
from radd.modules.auth.types import NON_PERSON_SOURCES
from radd.modules.items.slq.suggest import (
    Suggestion,
    SuggestResponse,
    operator_suggestions,
    quote_value,
    rank_suggestions,
    suggestions_for,
)
from radd.modules.items.slq.suggest_context import SuggestContext, detect
# One candidate cap, reused from the item dialect (RADD-897) — the three value
# queries below used to carry three different inline numbers.
from radd.modules.items.slq.suggest_values import MAX_SUGGESTIONS, SuggestScope
from radd.modules.projects.models import Project

from ..models import WorkCategory
from .catalog import FIELD_LABELS, ISSUE_PREFIX, WORKLOG_OPS, WorklogField

#: Offered as a field so the delegated half is discoverable rather than folklore.
_ISSUE_HINT = Suggestion(
    value=ISSUE_PREFIX, insert=ISSUE_PREFIX, label="issue.…", detail="Any field of the linked issue"
)


async def suggest_worklog(
    session: AsyncSession, *, actor: User, q: str, cursor: int | None
) -> SuggestResponse:
    position = len(q) if cursor is None else min(max(cursor, 0), len(q))
    detection = detect(q, position)

    # --- the delegated half -------------------------------------------------
    if detection.partial.startswith(ISSUE_PREFIX) or _field_is_delegated(detection):
        return await _delegate(session, actor=actor, q=q, cursor=position, detection=detection)

    if detection.context is SuggestContext.FIELD:
        return SuggestResponse(
            context=SuggestContext.FIELD,
            replace_from=detection.replace_from,
            suggestions=rank_suggestions(
                [
                    Suggestion(value=f.value, insert=f.value, label=f.value, detail=FIELD_LABELS[f])
                    for f in WorklogField
                    if f is not WorklogField.ISSUE
                ]
                + [
                    Suggestion(
                        value=WorklogField.ISSUE.value,
                        insert=WorklogField.ISSUE.value,
                        label="issue",
                        detail="The linked issue (IS EMPTY for general time)",
                    ),
                    _ISSUE_HINT,
                ],
                detection.partial,
            ),
        )

    if detection.context is SuggestContext.VALUE and detection.field:
        return SuggestResponse(
            context=SuggestContext.VALUE,
            replace_from=detection.replace_from,
            field=detection.field,
            suggestions=rank_suggestions(
                await _values(session, actor, detection.field), detection.partial
            ),
        )

    if detection.context is SuggestContext.OPERATOR and detection.field:
        field = _worklog_field(detection.field)
        # The item dialect's operator list for the field's op table — one spelling
        # of IN / NOT IN / IS EMPTY / IS NOT EMPTY for both bars (RADD-1429).
        items = operator_suggestions(WORKLOG_OPS[field]) if field else []
        return SuggestResponse(
            context=SuggestContext.OPERATOR,
            replace_from=detection.replace_from,
            field=detection.field,
            suggestions=rank_suggestions(items, detection.partial),
        )

    return SuggestResponse(
        context=detection.context, replace_from=detection.replace_from, suggestions=[]
    )


def _field_is_delegated(detection) -> bool:
    return bool(detection.field) and detection.field.startswith(ISSUE_PREFIX)


async def _delegate(
    session: AsyncSession, *, actor: User, q: str, cursor: int, detection
) -> SuggestResponse:
    """Splice `issue.` out, ask the item suggester, shift the offset back.

    Removing a fixed-width prefix at a known offset means the mapping is just
    `+len(prefix)` for anything at or after it — no re-parsing, and the caller's
    `replace_from` still points at the character the user is actually editing
    (the part AFTER `issue.`), so the completion drops in without re-typing it.
    """
    cut = _prefix_start(q, cursor, detection)
    trimmed = q[:cut] + q[cut + len(ISSUE_PREFIX) :]
    inner_cursor = cursor - len(ISSUE_PREFIX) if cursor > cut else cursor
    inner = await suggestions_for(
        session,
        q=trimmed,
        cursor=max(inner_cursor, 0),
        scope=await _actor_scope(session, actor),
        definitions_by_key={},
    )
    shift = len(ISSUE_PREFIX) if inner.replace_from >= cut else 0
    return SuggestResponse(
        context=inner.context,
        replace_from=inner.replace_from + shift,
        field=f"{ISSUE_PREFIX}{inner.field}" if inner.field else None,
        suggestions=inner.suggestions,
    )


def _prefix_start(q: str, cursor: int, detection) -> int:
    """Where the `issue.` being completed begins."""
    if detection.partial.startswith(ISSUE_PREFIX):
        return detection.replace_from
    marker = q.rfind(ISSUE_PREFIX, 0, cursor)
    return marker if marker >= 0 else detection.replace_from


def _worklog_field(name: str) -> WorklogField | None:
    try:
        return WorklogField(name)
    except ValueError:
        return None


async def _values(session: AsyncSession, actor: User, field_name: str) -> list[Suggestion]:
    """Value completions for the worklog's OWN fields. `issue.` values come from
    the item dialect via the delegation, so they are absent here by design."""
    field = _worklog_field(field_name)
    if field is WorklogField.AUTHOR:
        # People who can log time: active accounts that are neither a principal
        # row nor a mail-provisioned requester (RADD-1429 — `anyone@principals.
        # invalid` was offered as an author).
        people = await auth_service.list_users(
            session, active=True, sources_excluded=NON_PERSON_SOURCES, limit=MAX_SUGGESTIONS
        )
        return [Suggestion(value="me", insert="me", label="me", detail="You")] + [
            Suggestion(value=u.email, insert=quote_value(u.email), label=u.email, detail=u.name)
            for u in people
        ]
    if field is WorklogField.CATEGORY:
        cats = (await session.execute(select(WorkCategory).limit(MAX_SUGGESTIONS))).scalars().all()
        return [
            Suggestion(value=c.name, insert=quote_value(c.name), label=c.name, detail="")
            for c in cats
        ]
    if field is WorklogField.PROJECT:
        # RADD-839: only projects the actor can read complete here.
        readable = frozenset(await authz.readable_projects(session, actor))
        projects = (
            (await session.execute(select(Project).where(Project.id.in_(readable)).limit(MAX_SUGGESTIONS)))
            .scalars()
            .all()
        )
        return [
            Suggestion(value=p.key, insert=p.key, label=p.key, detail=p.name) for p in projects
        ]
    return []


async def _actor_scope(session: AsyncSession, actor: User) -> SuggestScope:
    """The delegated suggester runs project-UNSCOPED — a timesheet spans every
    project the actor can see, so narrowing to one project would hide exactly
    the cross-project rows the timesheet exists to show — but bounded by the
    actor's readable projects (RADD-839): keys+titles never complete from
    projects the actor can't read. `readable_projects` is request-memoised."""
    return SuggestScope(
        readable_project_ids=frozenset(await authz.readable_projects(session, actor))
    )


__all__ = ["suggest_worklog"]
