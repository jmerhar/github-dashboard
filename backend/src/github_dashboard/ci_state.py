"""A commit's CI state: GitHub's combined check state, or failing that, its workflow runs.

GitHub folds check runs and commit statuses into one state per commit. A workflow that fails
before it starts (a startup failure, as when Actions itself is down, or a workflow file that
does not parse) leaves no check run behind, so the commit reads as having no checks at all. Its
runs still record what happened, so a commit without a combined state takes its state from the
latest run of each workflow for it.
"""

from __future__ import annotations

from collections.abc import Iterable

from .models import WorkflowRun

#: How a run that ended badly concluded.
FAILED_RUN = {"failure", "timed_out", "startup_failure", "action_required"}
#: The events whose runs are a commit's CI. Scheduled runs and Dependabot's own jobs (its
#: version updates and dependency graph, event ``dynamic``) also run against the default
#: branch's head, but say nothing about whether that commit works.
CI_EVENTS = {"push", "pull_request", "pull_request_target", "merge_group"}


def from_runs(runs: Iterable[WorkflowRun]) -> str | None:
    """What a commit's CI runs add up to, in GitHub's words: PENDING while any is unfinished (a
    re-run included), else FAILURE when the latest run of any workflow failed, SUCCESS when one
    succeeded, and None when there are none."""
    ci = [run for run in runs if run.event in CI_EVENTS]
    if any(run.status != "completed" for run in ci):
        return "PENDING"
    latest: dict[int, WorkflowRun] = {}
    for run in ci:
        seen = latest.get(run.workflow_github_id)
        if seen is None or run.created_at > seen.created_at:
            latest[run.workflow_github_id] = run
    if any(run.conclusion in FAILED_RUN for run in latest.values()):
        return "FAILURE"
    if any(run.conclusion == "success" for run in latest.values()):
        return "SUCCESS"
    return None


def effective(
    rollup: str | None, repo_id: int, sha: str | None, runs: Iterable[WorkflowRun]
) -> str | None:
    """A commit's state: GitHub's combined state when it has one, else what its runs say."""
    if rollup is not None or sha is None:
        return rollup
    return from_runs(run for run in runs if run.repo_id == repo_id and run.head_sha == sha)
