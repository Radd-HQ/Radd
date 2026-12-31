"""Roles as data (spec 06). Builtins are ensured at startup; their permission
sets are immutable (except the Baseline's), and only an unreferenced custom
role may be deleted (409 otherwise)."""

import uuid
from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from radd.exceptions import ConflictError, ForbiddenError, NotFoundError
from radd.kernel import changes
from radd.modules.events import service as events
from radd.modules.projects.models import Project

from . import authz
from .models import Role, User
from .schemas import RoleCreate, RoleUpdate
from .types import (
    BUILTIN_ROLES,
    AuthEntity,
    AuthEvent,
    BuiltinRoleKey,
    expand_permissions,
    relation_contains,
    relations_held,
    split_permission,
)


# --- pure guards (unit-tested) ---


def ensure_permissions_mutable(role: Role) -> None:
    """Builtin permission sets are fixed — except the Baseline's, which exists to
    be edited (RADD-773). It stays builtin so it cannot be deleted: a missing
    baseline would silently drop every non-admin to no access at all."""
    if role.is_builtin and role.key != BuiltinRoleKey.BASELINE.value:
        raise ConflictError(
            AuthEntity.ROLE, reason=f"builtin role '{role.key}' has an immutable permission set"
        )


def ensure_deletable(role: Role, *, referenced: bool) -> None:
    if role.is_builtin:
        raise ConflictError(AuthEntity.ROLE, reason=f"builtin role '{role.key}' cannot be deleted")
    if referenced:
        raise ConflictError(
            AuthEntity.ROLE,
            reason=f"role '{role.key}' is still assigned to members, teams, or instance-wide",
        )


# --- delegation coverage (D14, RADD-826) — policy, so it lives here, not in a router ---


def uncovered_atoms(actor_permissions: Iterable[str], role: Role) -> list[str]:
    """The atoms of `role` a holder of `actor_permissions` does NOT cover, sorted.
    Relation-qualified atoms compare by the lattice: holding item.update (@any)
    covers granting item.update@own. Pure — the batch and the single check
    below share it."""
    held_set = frozenset(actor_permissions)
    missing: list[str] = []
    for atom in sorted(expand_permissions(set(role.permissions))):
        base, relation = split_permission(atom)
        held = relations_held(held_set, base)
        if not any(relation_contains(h, relation) for h in held):
            missing.append(atom)
    return missing


async def ensure_delegated_role_coverage(
    session: AsyncSession, actor: User, role: Role, project: Project
) -> None:
    """D14 (RADD-826): a DELEGATE cannot hand out atoms they do not hold — and
    the intersection is SCOPE-AWARE: "holds the atom at the scope of the grant
    being made". A project admin granting within their project passes on their
    project-scoped holdings; lacking an atom globally is not a refusal (without
    this, delegation mostly refuses)."""
    actor_permissions = await authz.effective_permissions(session, actor, project=project)
    missing = uncovered_atoms(actor_permissions, role)
    if missing:
        shown = ", ".join(missing[:5]) + ("…" if len(missing) > 5 else "")
        raise ForbiddenError(
            f"'{role.key}' carries atoms you do not hold on {project.key}: {shown}"
        )


async def delegable_role_ids(
    session: AsyncSession, actor: User, roles: Iterable[Role], project: Project
) -> set[uuid.UUID]:
    """The roles among `roles` the delegate may hand out on `project`: ONE
    permission resolution for the whole list (RADD-1429 — the assignable-role
    picker used to resolve the actor's permissions once per role)."""
    actor_permissions = await authz.effective_permissions(session, actor, project=project)
    return {role.id for role in roles if not uncovered_atoms(actor_permissions, role)}


# --- roles ---


async def ensure_builtin_roles(session: AsyncSession) -> None:
    """Seed the builtin roles and CONVERGE the immutable ones on BUILTIN_ROLES at
    every startup, auditing each correction as `role.updated` (RADD-1305). The
    Baseline is insert-only: admins edit it, so its default changes by migration."""
    existing = {
        role.key: role
        for role in (await session.execute(select(Role).where(Role.is_builtin))).scalars()
    }
    for spec in BUILTIN_ROLES:
        wanted = [str(permission) for permission in spec.permissions]
        role = existing.get(spec.key)
        if role is None:
            role = Role(
                key=spec.key,
                name=spec.name,
                description=spec.description,
                permissions=wanted,
                is_builtin=True,
                position=spec.position,
            )
            session.add(role)
            await session.flush()
            await _emit_role(session, AuthEvent.ROLE_CREATED, role, actor_id=None)
            continue
        if spec.key == BuiltinRoleKey.BASELINE:
            continue
        before = changes.snapshot(role, ROLE_FIELDS)
        role.permissions = wanted
        role.name = spec.name
        role.description = spec.description
        role.position = spec.position
        diff = changes.diff_object(role, before, collections=("permissions",))
        if diff:
            await session.flush()
            await _emit_role(session, AuthEvent.ROLE_UPDATED, role, actor_id=None, changes=diff)


async def list_roles(session: AsyncSession) -> list[Role]:
    result = await session.execute(select(Role).order_by(Role.position, Role.key))
    return list(result.scalars())


async def get_role(session: AsyncSession, role_id: uuid.UUID) -> Role:
    role = await session.get(Role, role_id)
    if role is None:
        raise NotFoundError(AuthEntity.ROLE, role_id)
    return role


async def role_by_key(session: AsyncSession, key: str) -> Role:
    role = await session.scalar(select(Role).where(Role.key == key))
    if role is None:
        raise NotFoundError(AuthEntity.ROLE, key)
    return role


async def roles_by_ids(session: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, Role]:
    if not ids:
        return {}
    result = await session.execute(select(Role).where(Role.id.in_(ids)))
    return {role.id: role for role in result.scalars()}


async def create_role(
    session: AsyncSession, data: RoleCreate, actor_id: uuid.UUID | None = None
) -> Role:
    existing = await session.scalar(select(Role.id).where(Role.key == data.key))
    if existing:
        raise ConflictError(AuthEntity.ROLE, data.key)
    position = data.position
    if position is None:
        highest = await session.scalar(select(func.max(Role.position)))
        position = (highest or 0) + 1
    role = Role(
        key=data.key,
        name=data.name,
        description=data.description,
        permissions=list(data.permissions),  # spec 93/A2: atoms are validated strings
        is_builtin=False,
        position=position,
    )
    session.add(role)
    await session.flush()
    await _emit_role(session, AuthEvent.ROLE_CREATED, role, actor_id=actor_id)
    return role


async def update_role(
    session: AsyncSession, role_id: uuid.UUID, data: RoleUpdate, actor_id: uuid.UUID | None = None
) -> Role:
    role = await get_role(session, role_id)
    before = changes.snapshot(role, ROLE_FIELDS)
    if data.permissions is not None:
        ensure_permissions_mutable(role)
        role.permissions = list(data.permissions)  # spec 93/A2: validated strings
        if role.key == BuiltinRoleKey.BASELINE.value:
            # This request already read the old baseline and memoised it
            # (RADD-773). Drop it, or the admin's own confirming read answers
            # with the value from before their edit.
            from . import authz

            authz.forget_baseline(session)
    if data.name is not None:
        role.name = data.name
    if data.description is not None:
        role.description = data.description
    if data.position is not None:
        role.position = data.position
    await session.flush()
    # Spec 123: permissions as added/removed — the payload's full list after
    # the change is what an auditor used to have to diff by eye.
    await _emit_role(
        session,
        AuthEvent.ROLE_UPDATED,
        role,
        actor_id=actor_id,
        changes=changes.diff_object(role, before, collections=("permissions",)),
    )
    return role


async def delete_role(
    session: AsyncSession, role_id: uuid.UUID, actor_id: uuid.UUID | None = None
) -> None:
    role = await get_role(session, role_id)
    from . import grants

    referenced = await grants.role_referenced(session, role_id)
    ensure_deletable(role, referenced=referenced)
    await _emit_role(session, AuthEvent.ROLE_DELETED, role, actor_id=actor_id)
    await session.delete(role)
    await session.flush()


#: What a role diff can mention.
ROLE_FIELDS: tuple[str, ...] = ("name", "description", "position", "permissions")


async def _emit_role(
    session: AsyncSession,
    event_type: AuthEvent,
    role: Role,
    *,
    actor_id: uuid.UUID | None,
    changes: list[dict] | None = None,
) -> None:
    await events.emit(
        session,
        event_type=event_type,
        entity_type=AuthEntity.ROLE,
        entity_id=role.id,
        actor_id=actor_id,
        payload={"key": role.key, "name": role.name, "permissions": list(role.permissions)},
        changes=changes,
    )
