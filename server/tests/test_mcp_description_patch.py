"""MCP update_item: description_append / description_replace patch the stored
description, so an agent sends the change and not the whole body (GitHub #56)."""

import uuid

import pytest

from radd.kernel.mcptools import InvalidArgumentsError, validate_arguments
from radd.modules.auth.models import User
from radd.modules.auth.types import InstanceRole
from radd.modules.items import mcptools
from radd.modules.items import service as items_service
from radd.modules.items.filters import DescriptionConflict
from radd.modules.items.mcpschemas import update_item_schema
from radd.modules.items.schemas import ItemCreate, ItemUpdate
from radd.modules.items.service import create_item, find_item_by_key
from radd.modules.mcp.protocol import JsonRpcRequest
from radd.modules.mcp.router import handle_request
from radd.modules.mcp.types import McpMethod
from radd.modules.projects import service as projects_service
from radd.modules.projects.schemas import ProjectCreate

BODY = "## Plan\n- [ ] first\n- [ ] second\n\nbanana\n"


async def _item(db, description=BODY):
    admin = User(
        email=f"dp-{uuid.uuid4().hex[:8]}@example.com",
        name="Patcher",
        instance_role=InstanceRole.ADMIN.value,
    )
    db.add(admin)
    await db.flush()
    project = await projects_service.create_project(
        db, ProjectCreate(key=f"DP{uuid.uuid4().hex[:4].upper()}", name="Patch"), actor_id=admin.id
    )
    created = await create_item(
        db, ItemCreate(project_id=project.id, title="t", description=description), actor=admin
    )
    return admin, created.key


async def _stored(db, key):
    item = await find_item_by_key(db, key)
    assert item is not None
    return item.description


async def test_append_keeps_the_stored_text(db):
    admin, key = await _item(db)
    await mcptools._update_item(db, admin, {"key": key, "description_append": "\nlast\n"})
    assert await _stored(db, key) == BODY + "\nlast\n"


@pytest.mark.parametrize("stored", ["ends mid-sentence", "one newline\n", "blank line\n\n"])
async def test_append_starts_a_new_paragraph(db, stored):
    admin, key = await _item(db, stored)
    await mcptools._update_item(db, admin, {"key": key, "description_append": "New text."})
    assert await _stored(db, key) == stored.rstrip("\n") + "\n\nNew text."


async def test_replace_swaps_one_passage(db):
    admin, key = await _item(db)
    args = {"key": key, "description_replace": {"old": "- [ ] first", "new": "- [x] first"}}
    await mcptools._update_item(db, admin, args)
    assert await _stored(db, key) == BODY.replace("- [ ] first", "- [x] first")


async def test_empty_new_deletes_the_passage(db):
    admin, key = await _item(db)
    await mcptools._update_item(
        db, admin, {"key": key, "description_replace": {"old": "banana\n", "new": ""}}
    )
    assert await _stored(db, key) == BODY.replace("banana\n", "")


async def test_replace_then_append_in_one_call(db):
    admin, key = await _item(db)
    await mcptools._update_item(
        db,
        admin,
        {
            "key": key,
            "description_replace": {"old": "second", "new": "2nd"},
            "description_append": "end",
        },
    )
    assert await _stored(db, key) == BODY.replace("second", "2nd") + "\nend"


async def test_an_empty_description_can_be_appended_to(db):
    admin, key = await _item(db, description="")
    await mcptools._update_item(db, admin, {"key": key, "description_append": "first"})
    assert await _stored(db, key) == "first"


@pytest.mark.parametrize(
    ("old", "message"),
    [("zzz", "not found"), ("- [ ]", "more than once"), ("", "needs")],
)
async def test_replace_needs_exactly_one_match_and_writes_nothing_otherwise(db, old, message):
    admin, key = await _item(db)
    with pytest.raises(ValueError, match=message):
        await mcptools._update_item(
            db, admin, {"key": key, "description_replace": {"old": old, "new": "x"}}
        )
    assert await _stored(db, key) == BODY


async def test_overlapping_matches_count_as_more_than_one(db):
    admin, key = await _item(db, description="banana")
    with pytest.raises(ValueError, match="more than once"):
        await mcptools._update_item(
            db, admin, {"key": key, "description_replace": {"old": "ana", "new": "X"}}
        )
    assert await _stored(db, key) == "banana"


async def test_patch_and_full_description_are_not_combined(db):
    admin, key = await _item(db)
    with pytest.raises(ValueError, match="not both"):
        await mcptools._update_item(
            db, admin, {"key": key, "description": "new", "description_append": "x"}
        )
    assert await _stored(db, key) == BODY


async def test_an_edit_between_the_read_and_the_write_is_refused(db, monkeypatch):
    admin, key = await _item(db)
    stale = await items_service.get_item_by_key(db, key, actor=admin)
    await items_service.update_item(
        db, stale.id, ItemUpdate(description=BODY + "someone else\n"), actor=admin
    )

    async def read_before_the_edit(*_, **__):
        return stale

    monkeypatch.setattr(items_service, "get_item_by_key", read_before_the_edit)
    with pytest.raises(DescriptionConflict):
        await mcptools._update_item(db, admin, {"key": key, "description_append": "mine"})
    assert await _stored(db, key) == BODY + "someone else\n"


def test_schema_accepts_the_patch_options_and_rejects_a_bad_spec():
    schema = update_item_schema()
    update = {"key": "TD-1", "description_replace": {"old": "a", "new": "b"}}
    validate_arguments("update_item", schema, update)
    validate_arguments("update_item", schema, {"key": "TD-1", "description_append": "x"})
    with pytest.raises(InvalidArgumentsError):
        validate_arguments(
            "update_item", schema, {"key": "TD-1", "description_replace": {"old": "a"}}
        )


async def _call(db, admin, arguments):
    request = JsonRpcRequest(
        method=McpMethod.TOOLS_CALL,
        params={"name": "update_item", "arguments": arguments},
        id=1,
    )
    return await handle_request(db, admin, request)


# The dispatcher rolls the session back on a refusal, so each test ends at its refusal.


async def test_a_failed_match_is_a_tool_error_through_the_dispatcher(db):
    admin, key = await _item(db)
    refused = await _call(
        db, admin, {"key": key, "description_replace": {"old": "zzz", "new": "x"}}
    )
    assert refused["isError"] is True
    assert "not found" in refused["content"][0]["text"]


async def test_a_stale_read_is_a_tool_error_through_the_dispatcher(db, monkeypatch):
    admin, key = await _item(db)
    stale = await items_service.get_item_by_key(db, key, actor=admin)
    await items_service.update_item(
        db, stale.id, ItemUpdate(description=BODY + "someone else\n"), actor=admin
    )

    async def read_before_the_edit(*_, **__):
        return stale

    monkeypatch.setattr(items_service, "get_item_by_key", read_before_the_edit)
    conflict = await _call(db, admin, {"key": key, "description_append": "mine"})
    assert conflict["isError"] is True


async def test_a_patch_is_applied_through_the_dispatcher(db):
    admin, key = await _item(db)
    applied = await _call(db, admin, {"key": key, "description_append": "ok"})
    assert applied["isError"] is False
    assert await _stored(db, key) == BODY + "\nok"
