"""GitHub Actions: workflows switched off, schedules that stopped firing, CI getting slower, and
CI that only passes on a second try."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from statistics import median
from typing import Any

from cronsim import CronSim, CronSimError

from ..models import WorkflowRun
from . import Context, Finding

#: A schedule whose expected runs reach further back than the runs kept on first sight is not
#: judged: its runs may simply not have been read.
JUDGED_WINDOW = timedelta(days=28)
#: How long after its time a scheduled run may start and be read before it counts as missed.
SCHEDULE_GRACE = timedelta(hours=1)
#: The least slowdown worth a finding, however large the percentage.
MIN_SLOWDOWN = 60


def _watched(workflow: Any, params: dict[str, Any]) -> bool:
    """Whether a workflow rule looks at a workflow's repository: not archived, and a fork only
    with ``forks``, since GitHub does not run an upstream's schedules in a fork."""
    return not workflow.repo.archived and (params["forks"] or not workflow.repo.fork)


def disabled(ctx: Context, params: dict[str, Any]) -> list[Finding]:
    """A workflow GitHub switched off for inactivity (urgent: its schedule silently stopped), or
    one switched off by hand (a warning). Forks only with ``forks``."""
    found = []
    for workflow in ctx.workflows:
        repo = workflow.repo
        if not _watched(workflow, params) or workflow.state not in {
            "disabled_inactivity",
            "disabled_manually",
        }:
            continue
        inactive = workflow.state == "disabled_inactivity"
        found.append(
            Finding(
                key=f"workflow_disabled:{repo.name}:{workflow.github_id}",
                rule="rule.workflow_disabled",
                severity="urgent" if inactive else "warn",
                repo=repo.name,
                title=(
                    f"GitHub disabled {workflow.name} for inactivity"
                    if inactive
                    else f"{workflow.name} is disabled"
                ),
                detail="Enable it again from the workflow's page on GitHub.",
                url=f"{repo.url}/actions/workflows/{workflow.path.rsplit('/', 1)[-1]}",
            )
        )
    return found


def _expected(crons: list[str], now: datetime) -> datetime | None:
    """The latest moment by which a scheduled run should have happened and been read: the most
    recent time any of the crons fired before ``SCHEDULE_GRACE`` ago, which leaves room for
    GitHub starting scheduled runs late and for the runs being read only every few minutes."""
    due = []
    for expression in crons:
        try:
            due.append(next(CronSim(expression, now - SCHEDULE_GRACE, reverse=True)))
        except CronSimError, StopIteration:
            continue
    return max(due) if due else None


def overdue(ctx: Context, params: dict[str, Any]) -> list[Finding]:
    """Urgent: an active scheduled workflow with no scheduled run since it was last due. Forks
    only with ``forks``."""
    last_scheduled: dict[int, datetime] = {}
    for run in ctx.runs:
        if run.event == "schedule":
            seen = last_scheduled.get(run.workflow_github_id)
            if seen is None or run.created_at > seen:
                last_scheduled[run.workflow_github_id] = run.created_at
    found = []
    for workflow in ctx.workflows:
        repo = workflow.repo
        if not _watched(workflow, params) or workflow.state != "active" or not workflow.crons:
            continue
        due = _expected(workflow.crons, ctx.now)
        if due is None or due < ctx.now - JUDGED_WINDOW or workflow.created_at > due:
            continue
        last = last_scheduled.get(workflow.github_id)
        if last is not None and last >= due:
            continue
        found.append(
            Finding(
                key=f"schedule_overdue:{repo.name}:{workflow.github_id}",
                rule="rule.schedule_overdue",
                severity="urgent",
                repo=repo.name,
                title=(
                    f"{workflow.name} has not run on schedule since {last:%Y-%m-%d}"
                    if last
                    else f"{workflow.name} has not run on its schedule"
                ),
                detail=f"It should run on {', '.join(workflow.crons)} (UTC).",
                url=f"{repo.url}/actions/workflows/{workflow.path.rsplit('/', 1)[-1]}",
            )
        )
    return found


def _by_workflow(runs: list[WorkflowRun]) -> dict[tuple[int, int], list[WorkflowRun]]:
    """Runs grouped by repository and workflow."""
    grouped: dict[tuple[int, int], list[WorkflowRun]] = defaultdict(list)
    for run in runs:
        grouped[(run.repo_id, run.workflow_github_id)].append(run)
    return grouped


def _minutes(seconds: float) -> str:
    return f"{seconds / 60:.1f} min" if seconds >= 60 else f"{seconds:.0f} s"


def slower(ctx: Context, params: dict[str, Any]) -> list[Finding]:
    """A warning for a workflow whose successful runs of the last 7 days take ``percent`` longer
    in the median than over the 30 days before, by a minute at least, with ``min_runs`` runs in
    each period."""
    repos = {repo.id: repo for repo in ctx.repos}
    recent_from, baseline_from = ctx.now - timedelta(days=7), ctx.now - timedelta(days=37)
    done = [
        run
        for run in ctx.runs
        if run.conclusion == "success"
        and run.duration is not None
        and run.created_at >= baseline_from
    ]
    found = []
    for (repo_id, workflow_id), runs in sorted(_by_workflow(done).items()):
        repo = repos.get(repo_id)
        if repo is None or repo.archived:
            continue
        recent = [run.duration for run in runs if run.created_at >= recent_from]
        baseline = [run.duration for run in runs if run.created_at < recent_from]
        if min(len(recent), len(baseline)) < max(params["min_runs"], 1):
            continue
        now_takes, used_to = median(recent), median(baseline)
        if now_takes - used_to < MIN_SLOWDOWN or now_takes <= used_to * (
            1 + params["percent"] / 100
        ):
            continue
        name = max(runs, key=lambda run: run.created_at).name
        found.append(
            Finding(
                key=f"ci_slower:{repo.name}:{workflow_id}",
                rule="rule.ci_slower",
                severity="warn",
                repo=repo.name,
                title=f"{name} got slower: {_minutes(now_takes)}, from {_minutes(used_to)}",
                detail="The median successful run of the last 7 days, against the 30 days before.",
                url=f"{repo.url}/actions",
            )
        )
    return found


def flaky(ctx: Context, params: dict[str, Any]) -> list[Finding]:
    """A warning for a workflow with ``reruns`` or more runs in the last ``days`` that passed
    only on a later attempt."""
    repos = {repo.id: repo for repo in ctx.repos}
    since = ctx.now - timedelta(days=params["days"])
    passed_late = [
        run
        for run in ctx.runs
        if run.conclusion == "success" and run.attempt > 1 and run.created_at >= since
    ]
    found = []
    for (repo_id, workflow_id), runs in sorted(_by_workflow(passed_late).items()):
        repo = repos.get(repo_id)
        if repo is None or repo.archived or len(runs) < params["reruns"]:
            continue
        name = max(runs, key=lambda run: run.created_at).name
        found.append(
            Finding(
                key=f"flaky:{repo.name}:{workflow_id}",
                rule="rule.flaky",
                severity="warn",
                repo=repo.name,
                title=f"{name} passed only on a re-run {len(runs)} times",
                detail=f"In the last {params['days']} days.",
                url=f"{repo.url}/actions",
            )
        )
    return found
