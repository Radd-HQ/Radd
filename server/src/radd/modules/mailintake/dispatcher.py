"""In-process loops: the IMAP poller (spec 47), the outbound consumer (spec 62) and the
email-copy cleanup (RADD-1048), started whenever this process runs workers. None is gated on the
environment (RADD-970): `PeriodicLoop.enabled` is sync, so each loop's own first
query decides whether there is anything to do — a mailbox added in Settings →
Email is polled on the next tick with no restart.
"""

from radd.config import settings
from radd.worker import PeriodicLoop

from . import outbound, poller, retention

_poll_loop = PeriodicLoop(
    poller.run_once,
    interval=lambda: settings.mail_poll_seconds,
    name="mailintake-poller",
    enabled=lambda: settings.run_workers,  # the ROWS decide; see the module docstring
)
_outbound_loop = PeriodicLoop(
    outbound.run_once,
    interval=lambda: settings.mail_outbound_poll_seconds,
    name="mailintake-outbound",
    enabled=lambda: settings.run_workers,  # web-only process skips (spec 48 worker split)
)
_retention_loop = PeriodicLoop(
    retention.run_once,
    interval=lambda: settings.mail_raw_sweep_seconds,
    name="mailintake-retention",
    enabled=lambda: settings.run_workers,
    # An upgrade must leave time to switch the cleanup off before it first deletes anything.
    sleep_first=True,
)


async def start() -> None:
    await _poll_loop.start()
    await _outbound_loop.start()
    await _retention_loop.start()


async def stop() -> None:
    await _poll_loop.stop()
    await _outbound_loop.stop()
    await _retention_loop.stop()
