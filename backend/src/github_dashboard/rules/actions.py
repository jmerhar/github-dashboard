"""GitHub Actions: workflows switched off, schedules that stopped firing, workflows whose own runs
keep failing, CI getting slower, and CI that only passes on a second try."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from statistics import median
from typing import Any

from cronsim import CronSim, CronSimError

from ..ci_state import FAILED_RUN
from ..models import Workflow, WorkflowRun
from . import Context, Finding

#: A schedule whose expected runs reach further back than the runs kept on first sight is not
#: judged: its runs may simply not have been read.
JUDGED_WINDOW = timedelta(days=28)
#: The least slowdown worth a finding, however large the percentage.
MIN_SLOWDOWN = 60
#: A scheduled workflow's own runs: its scheduled runs, and the runs started by hand, which is how
#: a failed one is usually tried again.
SCHEDULED_EVENTS = frozenset({"schedule", "workflow_dispatch"})
#: Events whose runs no other rule judges: schedules, hand-started runs and releases. Pushes count
#: too, except to the default branch, whose checks the CI-failing rule judges.
OWN_EVENTS = SCHEDULED_EVENTS | {"release"}
#: Conclusions that say nothing about whether a run works.
NEUTRAL = frozenset({"cancelled", "skipped", "neutral", "stale"})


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


def _expected(crons: list[str], now: datetime, grace: timedelta) -> datetime | None:
    """The latest moment by which a scheduled run should have happened and been read: the most
    recent time any of the crons fired before ``grace`` ago. GitHub starts scheduled runs late,
    by hours when it is busy, and the runs are read only every few minutes."""
    due = []
    for expression in crons:
        try:
            due.append(next(CronSim(expression, now - grace, reverse=True)))
        except CronSimError, StopIteration:
            continue
    return max(due) if due else None


def next_due(crons: list[str], now: datetime) -> datetime | None:
    """When any of the crons next fires after ``now``; None when none parses."""
    due = []
    for expression in crons:
        try:
            due.append(next(CronSim(expression, now)))
        except CronSimError, StopIteration:
            continue
    return min(due) if due else None


def is_overdue(workflow: Workflow, last: datetime | None, now: datetime, grace: timedelta) -> bool:
    """Whether an active scheduled workflow has had no scheduled run (the latest at ``last``)
    since it was last due more than ``grace`` ago. A schedule due before the window of runs kept
    on first sight, or before the workflow existed, is not judged."""
    if workflow.state != "active" or not workflow.crons:
        return False
    due = _expected(workflow.crons, now, grace)
    if due is None or due < now - JUDGED_WINDOW or workflow.created_at > due:
        return False
    return last is None or last < due


def last_scheduled(runs: list[WorkflowRun]) -> dict[int, datetime]:
    """When each workflow's latest scheduled run was created, by the workflow's GitHub id."""
    last: dict[int, datetime] = {}
    for run in runs:
        if run.event == "schedule":
            seen = last.get(run.workflow_github_id)
            if seen is None or run.created_at > seen:
                last[run.workflow_github_id] = run.created_at
    return last


def is_own_run(run: WorkflowRun, default_branch: str | None) -> bool:
    """Whether no other rule judges ``run``: a scheduled, hand-started or release run, or a push
    to a tag or a branch other than the default, such as a deploy branch. Pull requests, pushes
    to the default branch and Dependabot's branches are judged elsewhere."""
    if run.event in OWN_EVENTS:
        return True
    branch = run.branch or ""
    return (
        run.event == "push"
        and branch != (default_branch or "")
        and not branch.startswith("dependabot/")
    )


def failing_streak(runs: list[WorkflowRun], default_branch: str | None) -> list[WorkflowRun]:
    """A workflow's own runs that failed since its last success, the newest first: those
    :func:`is_own_run` takes that finished, cancelled and skipped ones left out."""
    decided = sorted(
        (
            run
            for run in runs
            if is_own_run(run, default_branch)
            and run.status == "completed"
            and run.conclusion not in NEUTRAL
        ),
        key=lambda run: run.created_at,
        reverse=True,
    )
    streak = []
    for run in decided:
        if run.conclusion not in FAILED_RUN:
            break
        streak.append(run)
    return streak


def overdue(ctx: Context, params: dict[str, Any]) -> list[Finding]:
    """Urgent: an active scheduled workflow with no scheduled run since it was last due more than
    ``grace_hours`` ago. Forks only with ``forks``."""
    grace = timedelta(hours=params["grace_hours"])
    latest = last_scheduled(ctx.runs)
    found = []
    for workflow in ctx.workflows:
        repo = workflow.repo
        last = latest.get(workflow.github_id)
        if not _watched(workflow, params) or not is_overdue(workflow, last, ctx.now, grace):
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


def workflow_failing(ctx: Context, params: dict[str, Any]) -> list[Finding]:
    """A workflow whose latest run of its own failed: a scheduled job, a release, a publish to a
    deploy branch or a tag (see :func:`is_own_run`). A warning, urgent once ``urgent_runs`` have
    failed in a row. A run started by hand counts, so a successful retry clears it. Forks only
    with ``forks``."""
    runs: dict[int, list[WorkflowRun]] = defaultdict(list)
    for run in ctx.runs:
        runs[run.workflow_github_id].append(run)
    found = []
    for workflow in ctx.workflows:
        repo = workflow.repo
        if not _watched(workflow, params):
            continue
        streak = failing_streak(runs[workflow.github_id], repo.default_branch)
        if not streak:
            continue
        count = len(streak)
        latest = streak[0]
        where = latest.branch if latest.event == "push" else latest.event
        found.append(
            Finding(
                key=f"workflow_failing:{repo.name}:{workflow.github_id}",
                rule="rule.workflow_failing",
                severity="urgent" if count >= params["urgent_runs"] else "warn",
                repo=repo.name,
                title=(
                    f"{workflow.name} failed its last {count} runs"
                    if count > 1
                    else f"{workflow.name} failed its last run"
                ),
                detail=(
                    f"Failing since {streak[-1].created_at:%Y-%m-%d %H:%M} UTC; "
                    f"the latest run on {where}."
                ),
                url=latest.url,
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
