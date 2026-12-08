"""The ``workflows`` and ``runs`` jobs: GitHub Actions for every repository that is not archived.

``workflows`` reads each repository's workflows, their state (GitHub disables a scheduled
workflow after 60 days without activity in the repository) and the cron expressions of their
``schedule`` triggers, from the workflow files themselves. ``runs`` reads the runs created since
shortly before the newest one stored, so a run still going when last read is read again, and
then the jobs of each run that has completed: how long each waited, ran, and on which runner.
"""

from __future__ import annotations

import logging
from collections.abc import Collection
from datetime import datetime, timedelta
from typing import Any

import yaml
from jigkit.db import session_scope
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..github.client import GitHub, GitHubError, NotFound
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
#: Rounds a run's jobs may fail to read before the run is given up on, so one run GitHub keeps
#: refusing cannot hold up the queue.
JOB_READ_ATTEMPTS = 3
#: Failed reads of each run's jobs since this process started.
_job_read_failures: dict[int, int] = {}


class PartialFailure(Exception):
    """Some repositories or runs could not be read; the rest were stored."""


def _raise_if_failed(failures: list[str], total: int, what: str) -> None:
    """End a job that skipped past failures as failed, naming the first."""
    if failures:
        raise PartialFailure(f"{len(failures)} of {total} {what} failed; the first: {failures[0]}")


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


async def active_repos(
    sessionmaker: async_sessionmaker[AsyncSession], only: Collection[str] | None = None
) -> list[tuple[int, str]]:
    """The id and name of every repository that is not archived, or of those of them named in
    ``only``."""
    query = select(Repo.id, Repo.name).where(Repo.archived.is_(False))
    if only is not None:
        query = query.where(Repo.name.in_(list(only)))
    async with sessionmaker() as db:
        rows = await db.execute(query)
        return [(row.id, row.name) for row in rows]


async def sync_workflows(
    github: GitHub,
    sessionmaker: async_sessionmaker[AsyncSession],
    owner: str,
    only: Collection[str] | None = None,
) -> None:
    """Store every workflow of every active repository, or of those named in ``only``, with its
    schedule. A repository that cannot be read is skipped and the job ends as failed once the
    others are stored."""
    repos = await active_repos(sessionmaker, only)
    failures = []
    for repo_id, name in repos:
        try:
            listed = await github.paginate(
                f"/repos/{owner}/{name}/actions/workflows", key="workflows"
            )
            found = []
            for item in listed:
                schedule: list[str] = []
                if item["path"].startswith(".github/workflows/"):
                    text = await github.text(f"/repos/{owner}/{name}/contents/{item['path']}")
                    schedule = crons(text)
                found.append((item, schedule))
        except GitHubError as error:
            failures.append(f"{name}: {error}")
            continue
        async with session_scope(sessionmaker) as db:
            await store_workflows(db, repo_id, found)
    _raise_if_failed(failures, len(repos), "repositories")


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
    github: GitHub,
    sessionmaker: async_sessionmaker[AsyncSession],
    owner: str,
    only: Collection[str] | None = None,
) -> None:
    """Store the recent runs of every active repository, or of those named in ``only``, then
    read the jobs of completed ones, and drop runs older than half a year. A repository or run
    that cannot be read is skipped, and the job ends as failed once everything else is stored."""
    now = utcnow()
    repos = await active_repos(sessionmaker, only)
    failures = []
    for repo_id, name in repos:
        async with sessionmaker() as db:
            newest = await db.scalar(
                select(func.max(WorkflowRun.created_at)).where(WorkflowRun.repo_id == repo_id)
            )
        since = (newest - OVERLAP) if newest else now - FIRST_WINDOW
        try:
            runs = await github.paginate(
                f"/repos/{owner}/{name}/actions/runs",
                {"created": f">={since:%Y-%m-%d}"},
                key="workflow_runs",
            )
        except GitHubError as error:
            failures.append(f"{name}: {error}")
            continue
        async with session_scope(sessionmaker) as db:
            await store_runs(db, repo_id, runs)
        try:
            await _reread_unfinished(github, sessionmaker, owner, repo_id, name, since, now)
        except GitHubError as error:
            failures.append(f"{name}: {error}")
    job_failures = await read_jobs(github, sessionmaker, owner)
    async with session_scope(sessionmaker) as db:
        await db.execute(delete(WorkflowRun).where(WorkflowRun.created_at < now - KEPT))
    _raise_if_failed(failures, len(repos), "repositories")
    _raise_if_failed(job_failures, JOBS_PER_ROUND, "job reads")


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


async def _reread_unfinished(
    github: GitHub,
    sessionmaker: async_sessionmaker[AsyncSession],
    owner: str,
    repo_id: int,
    name: str,
    since: datetime,
    now: datetime,
) -> None:
    """Read again, one by one, the runs stored unfinished that are older than the window the
    list was read for, so a run left queued or running when last seen does not stay so for good.
    A run GitHub no longer has is dropped; one past the half year kept is left to be dropped."""
    async with sessionmaker() as db:
        rows = await db.execute(
            select(WorkflowRun.github_id).where(
                WorkflowRun.repo_id == repo_id,
                WorkflowRun.status != "completed",
                WorkflowRun.created_at < since,
                WorkflowRun.created_at >= now - KEPT,
            )
        )
        stale = list(rows.scalars())
    for github_id in stale:
        try:
            run = await github.get(f"/repos/{owner}/{name}/actions/runs/{github_id}")
        except NotFound:
            async with session_scope(sessionmaker) as db:
                await db.execute(delete(WorkflowRun).where(WorkflowRun.github_id == github_id))
            continue
        async with session_scope(sessionmaker) as db:
            await store_runs(db, repo_id, [run])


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
) -> list[str]:
    """Read the jobs of completed runs whose jobs are not read yet, the newest first, so the
    recent runs the pages weigh most are read soonest, up to a round's worth. Returns the reads
    that failed.

    A run GitHub no longer has is marked read with no jobs. One that fails
    ``JOB_READ_ATTEMPTS`` times is given up on the same way, with a warning; until then it is
    tried again next round, and the others are read meanwhile.
    """
    async with sessionmaker() as db:
        rows = await db.execute(
            select(WorkflowRun.id, WorkflowRun.github_id, Repo.name)
            .join(Repo, Repo.id == WorkflowRun.repo_id)
            .where(WorkflowRun.status == "completed", WorkflowRun.jobs_read.is_(False))
            .order_by(WorkflowRun.created_at.desc())
            .limit(JOBS_PER_ROUND)
        )
        pending = rows.all()
    failures = []
    for run_id, github_id, name in pending:
        try:
            jobs = await github.paginate(
                f"/repos/{owner}/{name}/actions/runs/{github_id}/jobs", key="jobs"
            )
        except NotFound:
            jobs = []
        except GitHubError as error:
            attempts = _job_read_failures.get(github_id, 0) + 1
            _job_read_failures[github_id] = attempts
            if attempts < JOB_READ_ATTEMPTS:
                failures.append(f"{name} run {github_id}: {error}")
                continue
            logger.warning("giving up on the jobs of %s run %s: %s", name, github_id, error)
            jobs = []
        _job_read_failures.pop(github_id, None)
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
    return failures
