"""The nightly copy of the database, in ``DATA_DIR/backups``.

Everything the collector stores can be fetched again from GitHub, but the accounts, passkeys,
settings and finding history cannot, so the database copies itself once a night from
``SNAPSHOT_AT`` and keeps the newest ``SNAPSHOTS_KEPT``. A host backup of the data directory
then always holds a consistent copy, whatever it catches the live file doing.
"""

from __future__ import annotations

import logging
from datetime import datetime, time
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncEngine

from .config import Settings

logger = logging.getLogger(__name__)

PREFIX = "github-dashboard-"


async def snapshot_if_due(settings: Settings, engine: AsyncEngine, now: datetime) -> Path | None:
    """Tonight's copy of the database, once ``now`` (local time) has passed ``SNAPSHOT_AT``.

    Returns the copy written, or None when it was not due or already there. The copy is made
    under a temporary name and renamed once complete, so a half-written file is never taken for
    a backup; the oldest copies beyond ``SNAPSHOTS_KEPT`` are then removed.
    """
    if now.time() < time.fromisoformat(settings.snapshot_at):
        return None
    folder = settings.data_dir / "backups"
    target = folder / f"{PREFIX}{now.date().isoformat()}.db"
    if target.exists():
        return None
    folder.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".partial")
    partial.unlink(missing_ok=True)
    async with engine.connect() as connection:
        autocommit = await connection.execution_options(isolation_level="AUTOCOMMIT")
        await autocommit.exec_driver_sql("VACUUM INTO ?", (str(partial),))
    partial.rename(target)
    kept = sorted(folder.glob(f"{PREFIX}*.db"))
    for old in kept[: max(len(kept) - settings.snapshots_kept, 0)]:
        old.unlink()
    logger.info("snapshot written to %s", target)
    return target
