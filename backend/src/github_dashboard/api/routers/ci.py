"""The CI page: every workflow's health and timings over the last 30 days."""

from collections import defaultdict
from datetime import datetime, timedelta
from statistics import median

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ... import features
from ...billing import month_key, summarize
from ...ci_state import CI_EVENTS
from ...models import Repo, UsageItem, Workflow, WorkflowJob, WorkflowRun, utcnow
from ...rules import actions as rules
from ..deps import DbDep, ServicesDep, get_session, require_feature
from ..schemas import (
    CiOut,
    CiSummary,
    DayCount,
    RunnerUse,
    RunningRun,
    RunPoint,
    ScheduleOut,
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
#: The successful runs of each job the slowest jobs weigh: its latest, however long ago, so a
#: slow job that runs rarely still shows, while one long run is outvoted.
SLOW_LAST_RUNS = 10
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

    runner_use: dict[str, list[int]] = defaultdict(list)
    for run in runs:
        if run.event not in OWN_EVENTS:
            continue
        for job in run.jobs:
            if job.duration is not None:
                runner_use[job.runner].append(job.duration)
    slowest = await _slowest(db, include_forks)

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
    grace = timedelta(
        hours=(await features.load(db))["rule.schedule_overdue"].params["grace_hours"]
    )
    schedules = _schedules(list(workflows.values()), runs, now, grace, include_forks)
    return CiOut(
        usage=usage,
        summary=CiSummary(
            runs_7d=sum(run.created_at >= week for run in runs),
            success_7d=success([run for run in runs if run.created_at >= week]),
            minutes_7d=round(sum(job.duration or 0 for job in recent_jobs) / 60, 1),
            running=len(running),
        ),
        workflows=stats,
        schedules=schedules,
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


def _schedules(
    workflows: list[Workflow],
    runs: list[WorkflowRun],
    now: datetime,
    grace: timedelta,
    include_forks: bool,
) -> list[ScheduleOut]:
    """Every scheduled workflow of a repository that is not archived: its latest run, its
    failures since the last success, and whether it is overdue. Those failing or overdue come
    first, then the rest by repository."""
    by_workflow: dict[int, list[WorkflowRun]] = defaultdict(list)
    for run in runs:
        by_workflow[run.workflow_github_id].append(run)
    latest_scheduled = rules.last_scheduled(runs)
    found = []
    for flow in workflows:
        repo = flow.repo
        if not flow.crons or repo.archived or (repo.fork and not include_forks):
            continue
        own = by_workflow[flow.github_id]
        started = [run for run in own if run.event in rules.SCHEDULED_EVENTS]
        last = max(started, key=lambda run: run.created_at) if started else None
        found.append(
            ScheduleOut(
                repo=repo.name,
                fork=repo.fork,
                name=flow.name,
                url=f"{repo.url}/actions/workflows/{flow.path.rsplit('/', 1)[-1]}",
                state=flow.state,
                crons=flow.crons,
                last_at=last.created_at if last else None,
                last_status=last.status if last else None,
                last_conclusion=last.conclusion if last else None,
                last_url=last.url if last else None,
                failing=len(rules.failing_streak(own, repo.default_branch)),
                overdue=rules.is_overdue(flow, latest_scheduled.get(flow.github_id), now, grace),
                next_at=rules.next_due(flow.crons, now) if flow.state == "active" else None,
            )
        )
    found.sort(
        key=lambda s: (
            not (s.failing or s.overdue or s.state != "active"),
            s.repo.lower(),
            s.name.lower(),
        )
    )
    return found


async def _slowest(db: DbDep, include_forks: bool) -> list[SlowJob]:
    """The ten slowest jobs: each by the median of its latest successful runs (up to
    ``SLOW_LAST_RUNS``, of every run kept), with ``SLOW_MIN_RUNS`` at least, the repository's
    own runs only."""
    conditions = [
        WorkflowJob.conclusion == "success",
        WorkflowJob.duration.is_not(None),
        WorkflowRun.event.in_(OWN_EVENTS),
        Repo.archived.is_(False),
    ]
    if not include_forks:
        conditions.append(Repo.fork.is_(False))
    rows = await db.execute(
        select(Repo.name, Repo.private, WorkflowRun.name, WorkflowJob.name, WorkflowJob.duration)
        .join(WorkflowRun, WorkflowRun.id == WorkflowJob.run_id)
        .join(Repo, Repo.id == WorkflowRun.repo_id)
        .where(*conditions)
        .order_by(WorkflowRun.created_at.desc())
    )
    times: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    private: dict[str, bool] = {}
    for repo, is_private, workflow, job, seconds in rows:
        private[repo] = is_private
        latest = times[(repo, workflow, job)]
        if len(latest) < SLOW_LAST_RUNS:
            latest.append(seconds)
    return sorted(
        (
            SlowJob(
                repo=r,
                private=private[r],
                workflow=w,
                job=j,
                p50=int(median(spans)),
                runs=len(spans),
            )
            for (r, w, j), spans in times.items()
            if len(spans) >= SLOW_MIN_RUNS
        ),
        key=lambda job: (-job.p50, job.repo, job.workflow, job.job),
    )[:10]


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
