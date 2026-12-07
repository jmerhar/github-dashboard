"""The CI page: every workflow's health and timings over the last 30 days."""

from collections import defaultdict
from datetime import timedelta
from statistics import median

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ... import features
from ...billing import month_key, summarize
from ...ci_state import CI_EVENTS
from ...models import Repo, UsageItem, Workflow, WorkflowRun, utcnow
from ..deps import DbDep, ServicesDep, get_session, require_feature
from ..schemas import (
    CiOut,
    CiSummary,
    DayCount,
    RunnerUse,
    RunningRun,
    RunPoint,
    SlowJob,
    UsageOut,
    UsageRunner,
    WorkflowStats,
)

router = APIRouter(
    prefix="/ci",
    tags=["ci"],
    # A login first, then the page's switch.
    dependencies=[Depends(get_session), Depends(require_feature("page.ci"))],
)

WINDOW = timedelta(days=30)
#: Runs drawn in each workflow's history.
RECENT = 20
#: How far back the slowest jobs look: recent enough to act on.
SLOW_WINDOW = timedelta(days=14)
#: The fewest successful runs a job needs to be ranked, so one long run is not taken for a
#: slow job.
SLOW_MIN_RUNS = 3
#: Events whose runs are the repository's own CI, scheduled jobs included; Dependabot's update
#: and dependency-graph jobs (``dynamic``) run on GitHub's account, not the plan's minutes.
OWN_EVENTS = CI_EVENTS | {"schedule", "workflow_dispatch", "workflow_run", "release"}
#: The conclusions that say nothing about whether CI works.
NEUTRAL = {"cancelled", "skipped", "neutral", "stale"}


def percentile(values: list[int], share: float) -> int | None:
    """The nearest-rank percentile of ``values``, or None for none."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(share * len(ordered) + 0.5) - 1))]


def success(runs: list[WorkflowRun]) -> float | None:
    """The share of decided runs that succeeded."""
    decided = [run for run in runs if run.status == "completed" and run.conclusion not in NEUTRAL]
    if not decided:
        return None
    return sum(run.conclusion == "success" for run in decided) / len(decided)


@router.get("")
async def ci(db: DbDep, services: ServicesDep, include_forks: bool = True) -> CiOut:
    """Summary, per-workflow statistics, the slowest jobs, runner use, runs per day and what is
    running now, from the runs of the last 30 days; forks' runs left out of every part without
    ``include_forks``."""
    now = utcnow()
    zone = services.settings.zone
    week = now - timedelta(days=7)
    rows = await db.execute(
        select(WorkflowRun)
        .where(WorkflowRun.created_at >= now - WINDOW)
        .options(selectinload(WorkflowRun.jobs), selectinload(WorkflowRun.repo))
        .order_by(WorkflowRun.created_at)
    )
    runs = [
        run
        for run in rows.scalars()
        if not run.repo.archived and (include_forks or not run.repo.fork)
    ]
    flows = await db.execute(select(Workflow).options(selectinload(Workflow.repo)))
    workflows = {flow.github_id: flow for flow in flows.scalars()}

    grouped: dict[tuple[str, int], list[WorkflowRun]] = defaultdict(list)
    for run in runs:
        grouped[(run.repo.name, run.workflow_github_id)].append(run)
    stats = []
    for (repo_name, workflow_id), group in grouped.items():
        flow = workflows.get(workflow_id)
        repo: Repo = group[-1].repo
        durations = [r.duration for r in group if r.conclusion == "success" and r.duration]
        queues = [j.queued for r in group for j in r.jobs if j.queued is not None]
        stats.append(
            WorkflowStats(
                repo=repo_name,
                fork=repo.fork,
                name=flow.name if flow else group[-1].name,
                state=flow.state if flow else None,
                url=(
                    f"{repo.url}/actions/workflows/{flow.path.rsplit('/', 1)[-1]}"
                    if flow
                    else f"{repo.url}/actions"
                ),
                scheduled=bool(flow and flow.crons),
                runs=len(group),
                success_7d=success([r for r in group if r.created_at >= week]),
                success_30d=success(group),
                p50=percentile(durations, 0.5),
                p95=percentile(durations, 0.95),
                queue_p50=percentile(queues, 0.5),
                recent=[
                    RunPoint(
                        conclusion=r.conclusion,
                        status=r.status,
                        duration=r.duration,
                        created_at=r.created_at,
                        url=r.url,
                    )
                    for r in group[-RECENT:]
                ],
            )
        )
    stats.sort(key=lambda s: (s.repo.lower(), s.name.lower()))

    job_times: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    runner_use: dict[str, list[int]] = defaultdict(list)
    for run in runs:
        if run.event not in OWN_EVENTS:
            continue
        for job in run.jobs:
            if job.duration is None:
                continue
            runner_use[job.runner].append(job.duration)
            if job.conclusion == "success" and run.created_at >= now - SLOW_WINDOW:
                job_times[(run.repo.name, run.name, job.name)].append(job.duration)
    slowest = sorted(
        (
            SlowJob(repo=r, workflow=w, job=j, p50=int(median(times)), runs=len(times))
            for (r, w, j), times in job_times.items()
            if len(times) >= SLOW_MIN_RUNS
        ),
        key=lambda job: (-job.p50, job.repo, job.workflow, job.job),
    )[:10]

    # Every local calendar day the 30-day window touches, counted in dates rather than in
    # 24-hour steps, which skip or repeat a date where the clocks change.
    first, today = (now - WINDOW).astimezone(zone).date(), now.astimezone(zone).date()
    days: dict[str, list[WorkflowRun]] = {
        (first + timedelta(days=step)).isoformat(): [] for step in range((today - first).days + 1)
    }
    for run in runs:
        days[run.created_at.astimezone(zone).date().isoformat()].append(run)

    running = [run for run in runs if run.status != "completed"]
    recent_jobs = [
        job
        for run in runs
        if run.created_at >= week and run.event in OWN_EVENTS
        for job in run.jobs
    ]
    usage = await _usage(db, now, include_forks)
    return CiOut(
        usage=usage,
        summary=CiSummary(
            runs_7d=sum(run.created_at >= week for run in runs),
            success_7d=success([run for run in runs if run.created_at >= week]),
            minutes_7d=round(sum(job.duration or 0 for job in recent_jobs) / 60, 1),
            running=len(running),
        ),
        workflows=stats,
        slowest_jobs=slowest,
        runners=sorted(
            (
                RunnerUse(runner=name, minutes=round(sum(times) / 60, 1), jobs=len(times))
                for name, times in runner_use.items()
            ),
            key=lambda use: -use.minutes,
        ),
        per_day=[
            DayCount(
                date=day,
                runs=len(group),
                failures=sum(
                    r.conclusion in {"failure", "timed_out", "startup_failure"} for r in group
                ),
            )
            for day, group in days.items()
        ],
        running=[
            RunningRun(
                repo=run.repo.name,
                name=run.name,
                status=run.status,
                created_at=run.created_at,
                url=run.url,
            )
            for run in reversed(running)
        ],
    )


async def _usage(db: DbDep, now, include_forks: bool) -> UsageOut | None:
    """The month's bill, or None before the billing job has read any of it. Forks are left out
    of it too when asked, as everywhere else on the page."""
    items = list(
        (await db.execute(select(UsageItem).where(UsageItem.month == month_key(now)))).scalars()
    )
    if not items:
        return None
    repos = list((await db.execute(select(Repo))).scalars())
    if not include_forks:
        forks = {repo.name for repo in repos if repo.fork}
        items = [item for item in items if item.repo not in forks]
    month = summarize(items, {repo.name for repo in repos if repo.private}, now)
    allowance = (await features.load(db))["rule.actions_spend"].params
    return UsageOut(
        month=month.month,
        days_elapsed=month.days_elapsed,
        days_in_month=month.days_in_month,
        runners=[
            UsageRunner(sku=r.sku, minutes=r.minutes, billable=r.billable) for r in month.runners
        ],
        billable=month.billable,
        forecast=month.forecast,
        included_minutes=allowance["included_minutes"],
        public_minutes=month.public_minutes,
        storage_gb=month.storage_gb,
        included_storage_gb=allowance["included_storage_mb"] / 1000,
        net=month.net,
        gross=month.gross,
    )
