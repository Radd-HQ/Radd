"""RADD-1429: reads that ran one query per row now run a bounded number per page.

Query counts are observed on the engine (`before_cursor_execute`), so these fail
the day a per-row lookup creeps back in. Live Postgres, rolled back.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import event

from radd.modules.auth.entityhost import AuthEntityHost
from radd.modules.auth.models import GlobalRoleGrant
from radd.modules.auth import roles as auth_roles
from radd.modules.auth.schemas import RoleCreate
from radd.modules.auth.types import Permission
from radd.modules.teams import service as teams_service
from radd.modules.teams.schemas import TeamCreate

from _factories import make_project, make_user


@dataclass
class _Row:
    project_id: uuid.UUID


class _Counter:
    def __init__(self, session):
        self.engine = session.bind.sync_engine
        self.count = 0

    def _record(self, *_args):
        self.count += 1

    def __enter__(self):
        event.listen(self.engine, "before_cursor_execute", self._record)
        return self

    def __exit__(self, *_exc):
        event.remove(self.engine, "before_cursor_execute", self._record)


async def test_visible_rows_resolves_per_project_not_per_row(db):
    """`visible_rows` loaded the project and resolved permissions once PER ROW;
    it now does both once per page. Readability itself is unchanged: rows in a
    project the member cannot read stay hidden."""
    member = await make_user(db)
    await auth_roles.ensure_builtin_roles(db)
    readable = [await make_project(db, "VB") for _ in range(3)]
    hidden = await make_project(db, "VH")
    reader = await auth_roles.create_role(
        db, RoleCreate(key=f"vr{uuid.uuid4().hex[:6]}", name="Reader", permissions=[Permission.ITEM_READ])
    )
    for project in readable:
        db.add(GlobalRoleGrant(project_id=project.id, user_id=member.id, role_id=reader.id))
    await db.flush()

    rows = [_Row(project.id) for project in readable for _ in range(20)] + [_Row(hidden.id)] * 20
    host = AuthEntityHost()
    with _Counter(db) as few:
        visible_few = await host.visible_rows(db, member, "rows-batching-probe", rows[:4])
    with _Counter(db) as many:
        visible_many = await host.visible_rows(db, member, "rows-batching-probe", rows)
    assert len(visible_few) == 4 and len(visible_many) == 60
    assert not any(row.project_id == hidden.id for row in visible_many)
    # Twenty times the rows over the same projects costs no more queries.
    assert many.count <= few.count


async def test_stewarded_team_ids_matches_the_per_team_check(db):
    steward = await make_user(db)
    owned = await teams_service.create_team(
        db, TeamCreate(name=f"O-{uuid.uuid4().hex[:6]}", owner_id=steward.id), actor_id=steward.id
    )
    other = await make_user(db)
    managed = await teams_service.create_team(
        db, TeamCreate(name=f"M-{uuid.uuid4().hex[:6]}", owner_id=other.id), actor_id=other.id
    )
    await teams_service.add_manager(db, managed.id, steward.id, actor_id=other.id)
    unrelated = await teams_service.create_team(
        db, TeamCreate(name=f"U-{uuid.uuid4().hex[:6]}", owner_id=other.id), actor_id=other.id
    )
    teams = [owned, managed, unrelated]

    expected = {t.id for t in teams if await teams_service.is_team_steward(db, steward.id, t)}
    assert expected == {owned.id, managed.id}
    with _Counter(db) as counter:
        batch = await teams_service.stewarded_team_ids(db, steward.id, [t.id for t in teams])
    assert batch == expected and counter.count == 1
    assert await teams_service.stewarded_team_ids(db, steward.id, []) == set()
