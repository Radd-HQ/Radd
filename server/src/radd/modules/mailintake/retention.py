"""How long the copy of an inbound message is kept (RADD-1033 stores it, RADD-1048 deletes it).

An admin's choice on Settings → Email: with the cleanup ON (the default) a copy goes once it is
older than the window, or its issue is gone; with it OFF nothing here deletes anything.

Bytes first, pointer second. The row is the only thing that knows where the bytes are, so a
storage host that refuses leaves the pointer in place and the next sweep tries again. One sweep
walks PAST a failure: every due copy gets its turn, however many before it cannot be deleted.
"""

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Select, insert, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from radd.clock import utcnow
from radd.db import SessionLocal
from radd.modules.attachments import service as attachments_service
from radd.modules.settings import service as settings_service
from radd.modules.settings.types import SettingKey

from .models import MailMessage, MailRawDiscard
from .types import RAW_SWEEP_BATCH

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RawPolicy:
    cleanup: bool
    days: int

    @property
    def stores(self) -> bool:
        """Whether a new message's copy is worth writing."""
        return not self.cleanup or self.days != 0

    def cutoff(self, now: datetime) -> datetime | None:
        """Copies older than this go; None deletes nothing. A negative window reads as "no
        limit", never as "everything" — the mistake that cannot be undone. So does one that
        reaches past the calendar."""
        if not self.cleanup or self.days < 0:
            return None
        try:
            return now - timedelta(days=self.days)
        except OverflowError:
            return None


async def policy(session: AsyncSession) -> RawPolicy:
    return RawPolicy(
        cleanup=bool(await settings_service.resolve(session, SettingKey.MAIL_RAW_CLEANUP)),
        days=int(await settings_service.resolve(session, SettingKey.MAIL_RAW_RETENTION_DAYS)),
    )


async def discard(session: AsyncSession, item_ids: Sequence[uuid.UUID] | Select) -> None:
    """Remember where these items' copies are, in the transaction that deletes the items.
    Recorded whatever the setting: with the cleanup off they wait, and are not lost track of."""
    await session.execute(
        insert(MailRawDiscard).from_select(
            ["storage_name", "host_id"],
            select(MailMessage.raw_storage_name, MailMessage.raw_host_id).where(
                MailMessage.item_id.in_(item_ids), MailMessage.raw_storage_name.is_not(None)
            ),
        )
    )


async def run_once() -> int:
    async with SessionLocal() as session:
        return await sweep(session)


async def sweep(session: AsyncSession) -> int:
    """One full pass; returns how many copies were deleted. Commits per batch, and reads the
    setting again for each, so switching the cleanup off stops a pass already under way."""
    deleted = await _sweep_discards(session) + await _sweep_expired(session)
    if deleted:
        logger.info("mailintake.retention: deleted %d email copies", deleted)
    return deleted


async def _sweep_expired(session: AsyncSession) -> int:
    deleted = 0
    after: tuple[datetime, uuid.UUID] | None = None
    while (cutoff := (await policy(session)).cutoff(utcnow())) is not None:
        due = select(MailMessage).where(
            MailMessage.raw_storage_name.is_not(None), MailMessage.created_at < cutoff
        )
        if after is not None:
            due = due.where(tuple_(MailMessage.created_at, MailMessage.id) > after)
        due = due.order_by(MailMessage.created_at, MailMessage.id).limit(RAW_SWEEP_BATCH)
        rows = list((await session.execute(due)).scalars())
        if not rows:
            break
        after = (rows[-1].created_at, rows[-1].id)
        for row in rows:
            if await _remove(session, row.raw_storage_name, row.raw_host_id):
                row.raw_storage_name = row.raw_host_id = row.raw_size_bytes = None
                deleted += 1
        await session.commit()
    return deleted


async def _sweep_discards(session: AsyncSession) -> int:
    deleted = 0
    after = ""
    while (await policy(session)).cutoff(utcnow()) is not None:
        rows = list(
            (
                await session.execute(
                    select(MailRawDiscard)
                    .where(MailRawDiscard.storage_name > after)
                    .order_by(MailRawDiscard.storage_name)
                    .limit(RAW_SWEEP_BATCH)
                )
            ).scalars()
        )
        if not rows:
            break
        after = rows[-1].storage_name
        for row in rows:
            if await _remove(session, row.storage_name, row.host_id):
                await session.delete(row)
                deleted += 1
        await session.commit()
    return deleted


async def _remove(session: AsyncSession, storage_name: str, host_id: uuid.UUID | None) -> bool:
    try:
        await attachments_service.remove_blob(session, storage_name, host_id=host_id)
    except Exception:  # noqa: BLE001 — logged by `remove_blob`; the pointer stays for next time
        return False
    return True
