"""Turning each round's findings into a history: what is new, what is still open, what resolved.

A finding stays one row from when it is first seen until a round no longer raises it, so
"first seen" means what it says, an urgent finding is notified once, and snoozing or
acknowledging it lasts as long as the problem does. A finding that grows more severe loses its
acknowledgement or snooze and is notified again; one that comes back after resolving starts a
new row.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from . import features, webhook
from .billing import month_key
from .github.client import GitHub
from .models import ExternalPull, Finding, Repo, SyncState, UsageItem, Workflow, WorkflowRun
from .rules import SEVERITIES, Context, all_rules
from .rules import Finding as Found

#: How long resolved findings are kept.
HISTORY = timedelta(days=365)
#: How far back the rules look at runs.
RUNS_WINDOW = timedelta(days=37)


@dataclass
class Round:
    """What one evaluation changed."""

    opened: list[Finding] = field(default_factory=list)
    escalated: list[Finding] = field(default_factory=list)
    resolved: list[Finding] = field(default_factory=list)


async def context(
    db: AsyncSession,
    now: datetime,
    owner: str,
    github: GitHub | None,
    *,
    webhook_since: datetime | None = None,
) -> Context:
    """Everything the rules look at, read from the database and the GitHub client.
    ``webhook_since`` is when the collector began waiting for webhook deliveries, when one is
    configured."""
    repos = await db.execute(select(Repo).options(selectinload(Repo.pull_requests)))
    jobs = await db.execute(select(SyncState))
    workflows = await db.execute(select(Workflow).options(selectinload(Workflow.repo)))
    runs = await db.execute(select(WorkflowRun).where(WorkflowRun.created_at >= now - RUNS_WINDOW))
    usage = await db.execute(select(UsageItem).where(UsageItem.month == month_key(now)))
    external = await db.execute(select(ExternalPull))
    return Context(
        now=now,
        owner=owner,
        repos=list(repos.scalars()),
        jobs={job.job: job for job in jobs.scalars()},
        needed_jobs=features.needed_jobs(await features.load(db)),
        rate=dict(github.rate) if github else {},
        token_expires_at=github.token_expires_at if github else None,
        workflows=list(workflows.scalars()),
        runs=list(runs.scalars()),
        usage=list(usage.scalars()),
        external=list(external.scalars()),
        webhook_since=webhook_since,
        webhook_last=await webhook.last_delivery(db) if webhook_since else None,
    )


def evaluate(ctx: Context, states: dict[str, features.FeatureState]) -> list[Found]:
    """Every enabled rule's findings."""
    found: list[Found] = []
    for key, rule in all_rules().items():
        state = states[key]
        if state.enabled:
            found.extend(rule(ctx, state.params))
    return found


async def record(db: AsyncSession, found: list[Found], now: datetime) -> Round:
    """Make the open findings match ``found``, and drop history older than a year."""
    changes = Round()
    rows = await db.execute(select(Finding).where(Finding.resolved_at.is_(None)))
    open_rows = {row.key: row for row in rows.scalars()}
    seen = set()
    for item in found:
        if item.key in seen:
            continue
        seen.add(item.key)
        row = open_rows.get(item.key)
        if row is None:
            row = Finding(key=item.key, first_seen_at=now)
            db.add(row)
            changes.opened.append(row)
        elif _rank(item.severity) < _rank(row.severity):
            row.acknowledged_at = None
            row.snoozed_until = None
            row.notified_at = None
            changes.escalated.append(row)
        row.rule, row.repo, row.severity = item.rule, item.repo, item.severity
        row.title, row.detail, row.url = item.title, item.detail, item.url
        row.last_seen_at = now
    for key, row in open_rows.items():
        if key not in seen:
            row.resolved_at = now
            changes.resolved.append(row)
    await db.execute(delete(Finding).where(Finding.resolved_at < now - HISTORY))
    await db.flush()
    return changes


def _rank(severity: str) -> int:
    return SEVERITIES.index(severity)  # type: ignore[arg-type]


def muted(row: Finding, now: datetime) -> bool:
    """Whether a finding is hidden: acknowledged, or snoozed until later."""
    return row.acknowledged_at is not None or (
        row.snoozed_until is not None and row.snoozed_until > now
    )
