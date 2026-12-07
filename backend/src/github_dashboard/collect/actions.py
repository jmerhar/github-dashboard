"""The ``workflows`` and ``runs`` jobs: GitHub Actions for every repository that is not archived.

``workflows`` reads each repository's workflows, their state (GitHub disables a scheduled
workflow after 60 days without activity in the repository) and the cron expressions of their
``schedule`` triggers, from the workflow files themselves. ``runs`` reads the runs created since
shortly before the newest one stored, so a run still going when last read is read again, and
then the jobs of each run that has completed: how long each waited, ran, and on which runner.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

import yaml
from jigkit.db import session_scope
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..github.client import GitHub
from ..models import Repo, Workflow, WorkflowJob, WorkflowRun, utcnow

logger = logging.getLogger(__name__)

#: How far back the first read of a repository's runs goes.
FIRST_WINDOW = timedelta(days=30)
#: How far before the newest stored run each later read starts, to catch runs still going.
OVERLAP = timedelta(days=2)
#: Runs kept, by when they were created.
KEPT = timedelta(days=180)
#: Runs whose jobs are read in one round; the rest wait for the next.
JOBS_PER_ROUND = 300


def _time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def crons(text: str | None) -> list[str]:
    """The cron expressions of a workflow file's ``schedule`` trigger.

    YAML 1.1 reads a bare ``on`` key as true, so both spellings are looked up. A file that does
    not parse, or has no schedule, has none.
    """
    if not text:
        return []
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError:
        return []
    if not isinstance(doc, dict):
        return []
    triggers = doc.get("on", doc.get(True))
    if not isinstance(triggers, dict):
        return []
    schedule = triggers.get("schedule") or []
    return [entry["cron"] for entry in schedule if isinstance(entry, dict) and entry.get("cron")]


async def active_repos(sessionmaker: async_sessionmaker[AsyncSession]) -> list[tuple[int, str]]:
    """The id and name of every repository that is not archived."""
    async with sessionmaker() as db:
        rows = await db.execute(select(Repo.id, Repo.name).where(Repo.archived.is_(False)))
        return [(row.id, row.name) for row in rows]


async def sync_workflows(
    github: GitHub, sessionmaker: async_sessionmaker[AsyncSession], owner: str
) -> None:
    """Store every workflow of every active repository, with its schedule."""
    for repo_id, name in await active_repos(sessionmaker):
        listed = await github.paginate(f"/repos/{owner}/{name}/actions/workflows", key="workflows")
        found = []
        for item in listed:
            schedule: list[str] = []
            if item["path"].startswith(".github/workflows/"):
                text = await github.text(f"/repos/{owner}/{name}/contents/{item['path']}")
                schedule = crons(text)
            found.append((item, schedule))
        async with session_scope(sessionmaker) as db:
            await store_workflows(db, repo_id, found)


async def store_workflows(
    db: AsyncSession, repo_id: int, found: list[tuple[dict[str, Any], list[str]]]
) -> None:
    """Make one repository's stored workflows match ``found``."""
    rows = await db.execute(select(Workflow).where(Workflow.repo_id == repo_id))
    existing = {row.github_id: row for row in rows.scalars()}
    seen = set()
    for item, schedule in found:
        seen.add(item["id"])
        row = existing.get(item["id"]) or Workflow(github_id=item["id"], repo_id=repo_id)
        row.name, row.path, row.state = item["name"], item["path"], item["state"]
        row.crons = schedule
        row.created_at = _time(item["created_at"])
        db.add(row)
    for github_id, row in existing.items():
        if github_id not in seen:
            await db.delete(row)


async def sync_runs(
    github: GitHub, sessionmaker: async_sessionmaker[AsyncSession], owner: str
) -> None:
    """Store the recent runs of every active repository, then read the jobs of completed ones,
    and drop runs older than half a year."""
    now = utcnow()
    for repo_id, name in await active_repos(sessionmaker):
        async with sessionmaker() as db:
            newest = await db.scalar(
                select(func.max(WorkflowRun.created_at)).where(WorkflowRun.repo_id == repo_id)
            )
        since = (newest - OVERLAP) if newest else now - FIRST_WINDOW
        runs = await github.paginate(
            f"/repos/{owner}/{name}/actions/runs",
            {"created": f">={since:%Y-%m-%d}"},
            key="workflow_runs",
        )
        async with session_scope(sessionmaker) as db:
            await store_runs(db, repo_id, runs)
    await read_jobs(github, sessionmaker, owner)
    async with session_scope(sessionmaker) as db:
        await db.execute(delete(WorkflowRun).where(WorkflowRun.created_at < now - KEPT))


async def store_runs(db: AsyncSession, repo_id: int, runs: list[dict[str, Any]]) -> None:
    """Add new runs and bring stored ones up to date. A run re-run after its jobs were read is
    read again."""
    ids = [run["id"] for run in runs]
    rows = await db.execute(select(WorkflowRun).where(WorkflowRun.github_id.in_(ids)))
    existing = {row.github_id: row for row in rows.scalars()}
    for run in runs:
        row = existing.get(run["id"]) or WorkflowRun(github_id=run["id"], repo_id=repo_id)
        attempt = run.get("run_attempt") or 1
        if row.jobs_read and (attempt != row.attempt or run["status"] != "completed"):
            row.jobs_read = False
        row.workflow_github_id = run["workflow_id"]
        row.name = run["name"] or ""
        row.event = run["event"]
        row.branch = run["head_branch"]
        row.head_sha = run["head_sha"]
        row.status = run["status"]
        row.conclusion = run["conclusion"]
        row.attempt = attempt
        row.url = run["html_url"]
        row.created_at = _time(run["created_at"])
        row.started_at = _time(run.get("run_started_at"))
        row.updated_at = _time(run["updated_at"])
        completed = run["status"] == "completed" and row.started_at is not None
        row.duration = int((row.updated_at - row.started_at).total_seconds()) if completed else None
        db.add(row)


def runner(labels: list[str]) -> str:
    """The kind of runner a job asked for, from its ``runs-on`` labels."""
    joined = " ".join(labels).lower()
    if "self-hosted" in joined:
        return "self-hosted"
    if "macos" in joined:
        return "macos"
    if "windows" in joined:
        return "windows"
    if "arm" in joined:
        return "linux-arm"
    return "linux"


def _seconds(start: str | None, end: str | None) -> int | None:
    begun, ended = _time(start), _time(end)
    if begun is None or ended is None:
        return None
    return max(0, int((ended - begun).total_seconds()))


async def read_jobs(
    github: GitHub, sessionmaker: async_sessionmaker[AsyncSession], owner: str
) -> None:
    """Read the jobs of completed runs whose jobs are not read yet, the oldest first, up to a
    round's worth."""
    async with sessionmaker() as db:
        rows = await db.execute(
            select(WorkflowRun.id, WorkflowRun.github_id, Repo.name)
            .join(Repo, Repo.id == WorkflowRun.repo_id)
            .where(WorkflowRun.status == "completed", WorkflowRun.jobs_read.is_(False))
            .order_by(WorkflowRun.created_at)
            .limit(JOBS_PER_ROUND)
        )
        pending = rows.all()
    for run_id, github_id, name in pending:
        jobs = await github.paginate(
            f"/repos/{owner}/{name}/actions/runs/{github_id}/jobs", key="jobs"
        )
        async with session_scope(sessionmaker) as db:
            await db.execute(delete(WorkflowJob).where(WorkflowJob.run_id == run_id))
            db.add_all(
                WorkflowJob(
                    run_id=run_id,
                    name=job["name"],
                    conclusion=job["conclusion"],
                    runner=runner(job.get("labels") or []),
                    queued=_seconds(job.get("created_at"), job.get("started_at")),
                    duration=_seconds(job.get("started_at"), job.get("completed_at")),
                )
                for job in jobs
            )
            run = await db.get(WorkflowRun, run_id)
            assert run is not None
            run.jobs_read = True
