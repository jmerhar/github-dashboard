"""The collector: the jobs that poll GitHub, each on its own interval, inside the app's process.

Built on jigkit's :class:`~jigkit.scheduler.Schedule`. Each job's outcome is kept in the
``sync_state`` table for the interface's status panel, and a round in which every job that ran
succeeded calls the heartbeat, so a push monitor notices a collector that stopped or keeps
failing. A job that no enabled feature needs is skipped, and counts as a success.

``refresh()`` wakes the schedule so every job runs at once, for the interface's refresh button.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from jigkit.db import session_scope
from jigkit.heartbeat import Heartbeat
from jigkit.notify import Sender
from jigkit.scheduler import Job, Schedule
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from .. import backups, features, findings, notifications
from ..config import Settings
from ..github.client import GitHub
from ..models import SyncState, utcnow
from . import actions, billing, repos

logger = logging.getLogger(__name__)

#: How often each job runs, in seconds. A round runs the due jobs in this order, so the rules
#: see what the fetching jobs stored in the same round.
INTERVALS = {
    "repos": 600.0,
    "workflows": 3600.0,
    "runs": 600.0,
    "billing": 21600.0,
    "findings": 300.0,
    "digest": 300.0,
    "snapshot": 900.0,
}


@dataclass
class Collector:
    """The background jobs, and the state the status panel reads."""

    settings: Settings
    engine: AsyncEngine
    sessionmaker: async_sessionmaker[AsyncSession]
    #: None when no token or owner is configured: then only the snapshot runs.
    github: GitHub | None
    heartbeat: Heartbeat | None = None
    #: Delivers the urgent notifications and the digest.
    sender: Sender | None = None
    now: Callable[[], datetime] = utcnow

    def __post_init__(self) -> None:
        self.wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        work: dict[str, Callable[[], Awaitable[None]]] = {
            "findings": self._findings,
            "digest": self._digest,
            "snapshot": self._snapshot,
        }
        if self.github is not None:
            work["repos"] = self._repos
            work["workflows"] = self._workflows
            work["runs"] = self._runs
            work["billing"] = self._billing
        self.jobs = {name: work[name] for name in INTERVALS if name in work}

    @property
    def schedule(self) -> Schedule:
        """A schedule over every job, reporting to this collector."""
        return Schedule(
            _Reporter(self),
            [
                Job(name, INTERVALS[name], lambda name=name: self.run(name), on_wake=True)
                for name in self.jobs
            ],
            wake=self.wake,
        )

    def start(self) -> None:
        """Begin polling, unless the configuration turns the collector off."""
        if not self.settings.scheduler_enabled:
            logger.info("collector disabled by configuration")
            return
        if self.github is None:
            logger.warning("GITHUB_OWNER or GITHUB_TOKEN is not set: nothing will be collected")
        self._task = asyncio.create_task(self.schedule.run(), name="collector")

    async def stop(self) -> None:
        """Stop polling and wait for the current job to unwind."""
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    def refresh(self) -> None:
        """Run every job now rather than when next due."""
        self.wake.set()

    async def run(self, name: str) -> bool:
        """Run one job if some enabled feature needs it, recording how it went.

        Returns False when the job failed, after recording the failure, so the schedule counts
        the round as failed without logging the error a second time.
        """
        async with session_scope(self.sessionmaker) as db:
            if name not in features.needed_jobs(await features.load(db)):
                return True
            state = await db.get(SyncState, name) or SyncState(job=name, failures=0)
            state.last_started_at = self.now()
            db.add(state)
        try:
            await self.jobs[name]()
        except Exception as error:
            logger.warning("collector job %s failed: %s", name, error)
            logger.debug("collector job %s", name, exc_info=error)
            async with session_scope(self.sessionmaker) as db:
                state = await db.get(SyncState, name)
                assert state is not None
                state.last_error_at = self.now()
                state.last_error = str(error) or type(error).__name__
                if not state.failures:
                    state.failing_since = state.last_error_at
                state.failures += 1
            return False
        async with session_scope(self.sessionmaker) as db:
            state = await db.get(SyncState, name)
            assert state is not None
            state.last_success_at = self.now()
            state.failures = 0
            state.failing_since = None
        return True

    async def _repos(self) -> None:
        assert self.github is not None and self.settings.github_owner
        owner = self.settings.github_owner
        nodes = await repos.fetch(self.github, owner)
        closed = await repos.fetch_dependabot_closed(self.github, owner)
        external = await repos.fetch_external(self.github, owner)
        async with session_scope(self.sessionmaker) as db:
            await repos.store(db, nodes, closed)
            await repos.store_external(db, external)

    async def _workflows(self) -> None:
        assert self.github is not None and self.settings.github_owner
        await actions.sync_workflows(self.github, self.sessionmaker, self.settings.github_owner)

    async def _runs(self) -> None:
        assert self.github is not None and self.settings.github_owner
        await actions.sync_runs(self.github, self.sessionmaker, self.settings.github_owner)

    async def _billing(self) -> None:
        assert self.github is not None and self.settings.github_owner
        now = self.now()
        lines = await billing.fetch(self.github, self.settings.github_owner, now)
        async with session_scope(self.sessionmaker) as db:
            await billing.store(db, lines, now)

    async def _findings(self) -> None:
        """Run the rules over what is stored, record the outcome, and send what is urgent."""
        now = self.now()
        async with session_scope(self.sessionmaker) as db:
            states = await features.load(db)
            ctx = await findings.context(db, now, self.settings.github_owner or "", self.github)
            await findings.record(db, findings.evaluate(ctx, states), now)
        url = self.settings.notify_url
        if url and self.sender and states["notify.urgent"].enabled:
            await notifications.send_urgent(
                self.sessionmaker, self.sender, url, now, self.settings.public_url
            )

    async def _digest(self) -> None:
        """Send today's digest once its time has passed."""
        url = self.settings.notify_url
        now = self.now()
        async with self.sessionmaker() as db:
            state = (await features.load(db))["notify.digest"]
            if not (url and self.sender and state.enabled):
                return
            sent = await db.get(SyncState, "digest_sent")
            last = sent.last_success_at if sent else None
            local = now.astimezone(self.settings.zone)
            if not notifications.digest_due(local, state.params["time"], last, self.settings.zone):
                return
            message = await notifications.digest_message(
                db, now, last, state.params["always"], self.settings.public_url
            )
        # Sent with the database released, so a slow service never holds it locked.
        if message is not None and not await self.sender.send([url], *message):
            raise RuntimeError("the digest could not be sent")
        async with session_scope(self.sessionmaker) as db:
            sent = await db.get(SyncState, "digest_sent")
            if sent is None:
                sent = SyncState(job="digest_sent", failures=0)
                db.add(sent)
            sent.last_success_at = now

    async def _snapshot(self) -> None:
        local = self.now().astimezone(self.settings.zone)
        await backups.snapshot_if_due(self.settings, self.engine, local)


class _Reporter:
    """The schedule's clock, and the heartbeat after a round that fully succeeded."""

    name = "collector"

    def __init__(self, collector: Collector) -> None:
        self._collector = collector

    def clock(self) -> float:
        return time.monotonic()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)

    def succeeded(self) -> None:
        if self._collector.heartbeat is not None:
            self._collector.heartbeat.beat()

    def problem(self, message: str) -> None:
        """Nothing: :meth:`Collector.run` records and logs its failures itself."""
