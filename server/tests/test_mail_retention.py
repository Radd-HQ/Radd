"""RADD-1048: old copies of inbound mail are deleted — only when they should be.

Deleting is permanent, so what is pinned here is mostly what is KEPT: everything while the cleanup
is off, and the newer copies while it is on. Bytes live on a real filesystem host, and the checks
look at the disk, not only at the row.
"""

import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from radd.clock import utcnow
from radd.config import settings
from radd.modules.attachments import hosts
from radd.modules.attachments import service as attachments_service
from radd.modules.attachments.schemas import StorageHostCreate
from radd.modules.attachments.types import DeliveryMode, StorageHostType
from radd.modules.items import service as items_service
from radd.modules.mailintake import dispatcher, intake, parsing, retention
from radd.modules.mailintake.models import MailMessage, MailRawDiscard
from radd.modules.mailintake.retention import RawPolicy
from radd.modules.projects import service as projects_service
from radd.modules.projects.schemas import ProjectCreate
from radd.modules.settings import service as settings_service
from radd.modules.settings.types import SettingKey, SettingScope

from _factories import make_user
from radd.modules.auth.types import InstanceRole


@pytest.fixture
async def db():
    """The sweep COMMITS; a savepoint keeps that inside the transaction this rolls back."""
    engine = create_async_engine(settings.database_url)
    async with engine.connect() as connection:
        outer = await connection.begin()
        async with AsyncSession(
            bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
        ) as session:
            yield session
        await outer.rollback()
    await engine.dispose()


@pytest.fixture
async def desk(db, tmp_path):
    actor = await make_user(db, role=InstanceRole.ADMIN, name="Desk")
    project = await projects_service.create_project(
        db, ProjectCreate(key=f"R{uuid.uuid4().hex[:5].upper()}", name="Desk")
    )
    await hosts.create_host(
        db,
        StorageHostCreate(
            name=f"mail-{uuid.uuid4().hex[:6]}", host_type=StorageHostType.FILESYSTEM,
            root_dir=str(tmp_path / "store"), delivery_mode=DeliveryMode.PROXY, is_default=True,
        ),
    )
    return actor, project, tmp_path / "store"


async def _set(db, key: SettingKey, value) -> None:
    await settings_service.set_value(db, key, SettingScope.INSTANCE, None, value)


async def _receive(db, project, age_days: int = 0) -> MailMessage:
    message_id = f"<{uuid.uuid4().hex}@ext>"
    raw = (
        f"Subject: Printer\r\nFrom: Cara <cara@customer.test>\r\nTo: help@radd-hq.com\r\n"
        f"Message-ID: {message_id}\r\n\r\nIt is on fire.\r\n"
    ).encode()
    await intake.accept(
        db, parsing.parse_email(raw), raw=raw, default_project_key=project.key,
        own_addresses={"help@radd-hq.com"},
    )
    row = await db.scalar(select(MailMessage).where(MailMessage.message_id == message_id))
    row.created_at = utcnow() - timedelta(days=age_days)
    await db.flush()
    return row


def _stored(store: Path) -> set[str]:
    return {path.name for path in store.rglob("*") if path.is_file()} if store.exists() else set()


async def test_by_default_a_copy_goes_after_thirty_days_and_not_before(db, desk):
    _actor, project, store = desk
    old, recent = await _receive(db, project, 31), await _receive(db, project, 29)
    old_name = old.raw_storage_name
    assert _stored(store) == {old_name, recent.raw_storage_name}

    assert await retention.sweep(db) == 1
    assert _stored(store) == {recent.raw_storage_name}
    await db.refresh(old)
    assert (old.raw_storage_name, old.raw_host_id, old.raw_size_bytes) == (None, None, None)
    assert await items_service.require_item(db, old.item_id)  # the issue is untouched
    assert await retention.sweep(db) == 0


async def test_with_the_cleanup_off_nothing_is_deleted_however_old(db, desk):
    actor, project, store = desk
    await _set(db, SettingKey.MAIL_RAW_CLEANUP, False)
    await _set(db, SettingKey.MAIL_RAW_RETENTION_DAYS, 0)  # ignored: "off" keeps every copy
    ancient, of_a_deleted_issue = await _receive(db, project, 4000), await _receive(db, project, 4000)
    before = _stored(store)
    assert len(before) == 2  # and new copies are still stored
    await items_service.delete_item(db, of_a_deleted_issue.item_id, actor)

    assert await retention.sweep(db) == 0
    assert _stored(store) == before
    await db.refresh(ancient)
    assert ancient.raw_storage_name in before


async def test_zero_days_keeps_none_and_reclaims_the_stored(db, desk):
    _actor, project, store = desk
    await _receive(db, project)
    await _set(db, SettingKey.MAIL_RAW_RETENTION_DAYS, 0)
    unstored = await _receive(db, project)
    assert unstored.raw_storage_name is None
    assert await retention.sweep(db) == 1
    assert _stored(store) == set()


@pytest.mark.parametrize("days", [-1, 10**9])
def test_a_window_that_makes_no_sense_deletes_nothing(days):
    assert RawPolicy(cleanup=True, days=days).cutoff(utcnow()) is None


async def test_deleting_an_issue_or_project_takes_its_copies(db, desk):
    actor, project, store = desk
    first, second = await _receive(db, project), await _receive(db, project)
    kept_elsewhere = await projects_service.create_project(
        db, ProjectCreate(key=f"K{uuid.uuid4().hex[:5].upper()}", name="Other")
    )
    kept = await _receive(db, kept_elsewhere)
    kept_name = kept.raw_storage_name

    await items_service.delete_item(db, first.item_id, actor)
    assert await retention.sweep(db) == 1
    assert _stored(store) == {second.raw_storage_name, kept_name}

    await projects_service.delete_project(db, project, actor_id=actor.id)
    assert await retention.sweep(db) == 1
    assert _stored(store) == {kept_name}
    assert (await db.execute(select(MailRawDiscard))).first() is None


async def test_copies_that_cannot_be_deleted_do_not_block_the_rest(db, desk, monkeypatch):
    """More failures than a batch holds, all older than the one that works."""
    _actor, project, store = desk
    monkeypatch.setattr(retention, "RAW_SWEEP_BATCH", 2)
    stuck = {(await _receive(db, project, 60 + n)).raw_storage_name for n in range(5)}
    await _receive(db, project, 31)
    remove = attachments_service.remove_blob

    async def refusing(session, storage_name, *, host_id):
        if storage_name in stuck:
            raise ConnectionError("host unreachable")
        await remove(session, storage_name, host_id=host_id)

    monkeypatch.setattr(attachments_service, "remove_blob", refusing)
    assert await retention.sweep(db) == 1
    assert _stored(store) == stuck

    monkeypatch.setattr(attachments_service, "remove_blob", remove)
    assert await retention.sweep(db) == 5  # still pointed at, so retried
    assert _stored(store) == set()


def test_an_upgrade_leaves_time_to_switch_the_cleanup_off():
    assert dispatcher._retention_loop._sleep_first
    assert settings.mail_raw_sweep_seconds >= 3600
