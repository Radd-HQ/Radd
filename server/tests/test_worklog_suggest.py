"""The worklog bar completes through the item dialect's helpers (RADD-1429).

Two things the audit found: `author =` offered every active `users` row — the
two principal rows and mail-provisioned requesters included, none of whom can
log time — and the dialect kept a private copy of the ranking, quoting and
operator list that `items.slq.suggest` now exports. Live Postgres, rolled back.
"""

import uuid

from sqlalchemy import update

from radd.modules.auth import principals, service as auth_service
from radd.modules.auth.models import User
from radd.modules.auth.types import NON_PERSON_SOURCES, UserSource
from radd.modules.items.slq.suggest import operator_values, quote_value
from radd.modules.timelogging import categories
from radd.modules.timelogging.slq.catalog import WORKLOG_OPS, WorklogField
from radd.modules.timelogging.slq.suggest import suggest_worklog

from _factories import make_user


async def test_author_suggestions_offer_people_only(db, admin):
    await principals.ensure_builtin_accounts(db)
    person = await make_user(db, name="Zed Person")
    requester = await make_user(
        db,
        name="Mailed In",
        email=f"req-{uuid.uuid4().hex[:8]}@customer.example",
        source=UserSource.EMAIL.value,
    )
    # Other suites commit users; keep this one's active set under the response
    # cap so a missing person means "filtered", never "cut off at 20".
    keep = {admin.id, person.id, requester.id, *principals.PRINCIPAL_IDS}
    await db.execute(update(User).where(User.id.notin_(keep)).values(active=False))

    response = await suggest_worklog(db, actor=admin, q="author = ", cursor=None)
    values = [s.value for s in response.suggestions]
    assert values[0] == "me"
    assert person.email in values
    assert requester.email not in values
    assert not any(value.endswith("@principals.invalid") for value in values)
    # The exclusion is what removed them: without it the directory offers the requester.
    unfiltered = {u.email for u in await auth_service.list_users(db, active=True)}
    assert requester.email in unfiltered
    assert set(values[1:]) == {
        u.email
        for u in await auth_service.list_users(
            db, active=True, sources_excluded=NON_PERSON_SOURCES
        )
    }


async def test_operator_completions_are_the_item_dialects(db, admin):
    """One operator list for both bars: `author` completes exactly what the item
    dialect would for an equality-with-membership field, including NOT IN."""
    response = await suggest_worklog(db, actor=admin, q="author ", cursor=None)
    values = [s.value for s in response.suggestions]
    assert values == operator_values(WORKLOG_OPS[WorklogField.AUTHOR])
    assert "NOT IN" in values
    # IN inserts as the item dialect inserts it — bare, the user opens the list.
    assert next(s.insert for s in response.suggestions if s.value == "IN") == "IN"


async def test_values_quote_like_the_item_dialect(db, admin):
    """A category named after a keyword, or carrying a space, must quote or the
    query will not parse; a plain word inserts bare. The bar's inserts are the
    item dialect's `quote_value`, so the rule cannot drift between the two."""
    assert quote_value("Order") == '"Order"'
    assert quote_value("Code Review") == '"Code Review"'
    assert quote_value("Development") == "Development"

    await categories.ensure_default_categories(db)
    response = await suggest_worklog(db, actor=admin, q="category = ", cursor=None)
    assert response.suggestions
    assert all(s.insert == quote_value(s.value) for s in response.suggestions)
