"""RADD-809 — the inspector explains both halves of the access system.

`permission_sources` gains a SPACE scope, channel provenance (membership /
team / grant) and role backlinks; `access.inspect.subject_access` explains the
spec-92 half (which grant rows reach a subject, with resource labels and the
default-open distinction); teams get the same treatment. All assertions
failed on the pre-change code (the fields/params did not exist).

DB-backed; flushed, never committed.
"""

import uuid
from datetime import timedelta

import pytest

from radd.clock import utcnow
from radd.modules.access import inspect as access_inspect, service as access_service
from radd.modules.access.types import Access, GrantSubject
from radd.modules.auth import authz, grants as auth_grants, principals, roles as auth_roles
from radd.modules.auth.models import GlobalRoleGrant, User
from radd.modules.auth.schemas import RoleCreate
from radd.modules.auth.types import BuiltinRoleKey, GrantVia, InstanceRole
from radd.modules.fields import service as fields_service
from radd.modules.fields.schemas import FieldDefinitionCreate
from radd.modules.fields.types import FieldType
from radd.modules.teams import service as teams_service
from radd.modules.teams.schemas import TeamCreate

from _factories import make_project


@pytest.fixture
async def member(db) -> User:
    user = User(
        email=f"insp-{uuid.uuid4().hex[:8]}@example.com",
        name="Inspected",
        instance_role=InstanceRole.MEMBER.value,
    )
    db.add(user)
    await db.flush()
    await auth_roles.ensure_builtin_roles(db)
    return user


async def _role(db, name, permissions):
    return await auth_roles.create_role(
        db, RoleCreate(key=f"insp{uuid.uuid4().hex[:6]}", name=name, permissions=permissions)
    )


async def test_sources_carry_channel_scope_and_backlink(db, member):
    project = await make_project(db, 'IN', "P")
    role = await _role(db, "Painters", ["item.update"])
    db.add(GlobalRoleGrant(project_id=project.id, user_id=member.id, role_id=role.id))
    await db.flush()

    sources = await authz.permission_sources(db, member, project=project)
    row = next(s for s in sources if s.permission == "item.update")
    assert row.kind == "role" and row.role_name == "Painters"
    assert row.role_id == role.id
    # RADD-929: a direct project entitlement IS a grant — there is no separate
    # "membership" channel for it to arrive through any more.
    assert row.scope == "project" and row.via == "grant"

    baseline_row = next(s for s in sources if s.kind == "baseline")
    baseline_role = await auth_roles.role_by_key(db, BuiltinRoleKey.BASELINE)
    assert baseline_row.role_id == baseline_role.id


async def test_sources_name_the_carrying_team(db, member):
    project = await make_project(db, 'IN', "P")
    role = await _role(db, "Wranglers", ["cycle.create"])
    team = await teams_service.create_team(db, TeamCreate(name=f"T{uuid.uuid4().hex[:6]}"))
    await teams_service.add_team_member(db, team.id, member.id)
    db.add(GlobalRoleGrant(project_id=project.id, team_id=team.id, role_id=role.id))

    sources = await authz.permission_sources(db, member, project=project)
    row = next(s for s in sources if s.permission == "cycle.create")
    assert row.via == "team" and row.via_team == team.name
    assert row.scope == "project"


async def test_sources_resolve_a_space_scope(db, member):
    from radd.modules.pages.models import PageSpace

    # The RADD-808 diagnostic scenario: Baseline narrowed, access via a
    # space-scoped role grant (baseline-first dedupe would otherwise claim
    # page.read for the floor).
    baseline = await auth_roles.role_by_key(db, BuiltinRoleKey.BASELINE)
    baseline.permissions = []
    await db.flush()

    space = PageSpace(name="Render", slug=f"sp{uuid.uuid4().hex[:6]}", position=1)
    db.add(space)
    await db.flush()
    role = await _role(db, "Wiki readers", ["page.read"])
    await auth_grants.create_grant(db, role_id=role.id, user_id=member.id, space_id=space.id)

    global_sources = await authz.permission_sources(db, member)
    assert not any(s.permission == "page.read" and s.kind == "role" for s in global_sources)

    space_sources = await authz.permission_sources(db, member, space_id=space.id)
    row = next(s for s in space_sources if s.permission == "page.read" and s.kind == "role")
    assert row.scope == "space" and row.via == "grant" and row.role_id == role.id


async def test_resource_access_names_subject_label_and_default(db, member):
    project = await make_project(db, 'IN', "P")
    definition = await fields_service.create_field(
        db,
        FieldDefinitionCreate(project_ids=[project.id], key="sal", name="Salary", type=FieldType.TEXT),
    )
    role = await _role(db, "Payroll", [])
    await access_service.add_grant(
        db,
        "field",
        str(definition.id),
        subject_type=GrantSubject.ROLE,
        subject_id=role.id,
        access=Access.WRITE.value,
        project_id=project.id,
    )
    # The member holds the role via a project membership.
    db.add(GlobalRoleGrant(project_id=project.id, user_id=member.id, role_id=role.id))
    await db.flush()

    role_ids = await auth_grants.held_role_ids_anywhere(db, member.id)
    assert role.id in role_ids
    sections = await access_inspect.subject_access(
        db,
        user_id=member.id,
        role_ids=role_ids,
        role_names={role.id: role.name},
    )
    fields_section = next(s for s in sections if s.resource_type == "field")
    assert fields_section.default_open is True
    row = next(r for r in fields_section.rows if r.resource_id == str(definition.id))
    assert row.resource_label == "Salary"
    assert row.subject_type == "role" and row.subject_name == "Payroll"
    assert row.project_id == project.id and row.project_key == project.key

    # Closed-by-default types report themselves so an empty list reads right.
    views_section = next(s for s in sections if s.resource_type == "view")
    assert views_section.default_open is False and views_section.hierarchical is True


async def test_team_access_reports_project_and_global_grants(db, member):
    project = await make_project(db, 'IN', "P")
    role = await _role(db, "Crew", ["item.read"])
    team = await teams_service.create_team(db, TeamCreate(name=f"T{uuid.uuid4().hex[:6]}"))
    db.add(GlobalRoleGrant(project_id=project.id, team_id=team.id, role_id=role.id))
    wiki_role = await _role(db, "Wiki", ["page.read"])
    await auth_grants.create_grant(db, role_id=wiki_role.id, team_id=team.id)

    atoms = await authz.team_permission_sources(db, team.id)
    # RADD-929: both rows are grants; the SCOPE is what distinguishes them, which
    # is the distinction that was actually meaningful. The old "attached" channel
    # listed a team's project entitlement a second time under a second name.
    on_project = next(a for a in atoms if a.permission == "item.read")
    assert on_project.via == "grant" and on_project.scope == "project"
    assert on_project.scope_label == project.key
    granted = next(a for a in atoms if a.permission == "page.read")
    assert granted.via == "grant" and granted.scope == "global"

    # A resource grant naming the team surfaces in the team's resource view.
    definition = await fields_service.create_field(
        db,
        FieldDefinitionCreate(project_ids=[project.id], key="tf", name="TeamField", type=FieldType.TEXT),
    )
    await access_service.add_grant(
        db,
        "field",
        str(definition.id),
        subject_type=GrantSubject.TEAM,
        subject_id=team.id,
        access=Access.READ.value,
    )
    sections = await access_inspect.subject_access(
        db, team_ids={team.id}, team_names={team.id: team.name}
    )
    fields_section = next(s for s in sections if s.resource_type == "field")
    row = next(r for r in fields_section.rows if r.resource_id == str(definition.id))
    assert row.subject_type == "team" and row.subject_name == team.name


# --- RADD-1429: the inspector follows the rules enforcement follows --------------


async def test_an_expired_grant_is_not_a_source(db, member):
    """`attributed_rows_for_user` built its own subject condition without the
    liveness clause, so the inspector named an expired grant as the reason for
    an atom `effective_permissions` no longer granted."""
    project = await make_project(db, 'IN', "P")
    role = await _role(db, "Lapsed", ["cycle.create"])
    db.add(
        GlobalRoleGrant(
            project_id=project.id,
            user_id=member.id,
            role_id=role.id,
            expires_at=utcnow() - timedelta(minutes=1),
        )
    )
    await db.flush()

    attributed = await auth_grants.attributed_rows_for_user(db, member.id)
    assert not any(row.role_id == role.id for row, *_ in attributed)
    sources = await authz.permission_sources(db, member, project=project)
    held = await authz.effective_permissions(db, member, project=project)
    assert not any(s.permission == "cycle.create" and s.kind == "role" for s in sources)
    assert "cycle.create" not in held


async def test_a_principal_grant_is_attributed_to_the_principal(db, member):
    """A role granted to Signed-in users reaches every account (spec 121), and
    the same query omitted it — the inspector could not explain an atom the
    person demonstrably held. It now names the principal as the carrier."""
    await principals.ensure_builtin_accounts(db)
    project = await make_project(db, 'IN', "P")
    role = await _role(db, "Contributors", ["item.create"])
    db.add(
        GlobalRoleGrant(project_id=project.id, user_id=principals.SIGNED_IN_ID, role_id=role.id)
    )
    await db.flush()

    held = await authz.effective_permissions(db, member, project=project)
    assert "item.create" in held
    sources = await authz.permission_sources(db, member, project=project)
    row = next(s for s in sources if s.permission == "item.create" and s.kind == "role")
    assert row.via is GrantVia.PRINCIPAL and row.via_principal == "Signed-in users"
    assert row.via_team is None and row.via_group is None
    assert row.scope == "project" and row.role_id == role.id
    # The inspector's subject set agrees with the resolvers.
    assert role.id in await auth_grants.held_role_ids_anywhere(db, member.id)
