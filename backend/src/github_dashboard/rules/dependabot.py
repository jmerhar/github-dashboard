"""Dependabot's pull requests: the clock towards GitHub pausing its version updates, and the
pull requests the merge job leaves alone."""

from __future__ import annotations

import re
from typing import Any, Literal

from ..ci_state import effective
from ..models import PullRequest, Repo
from . import Context, Finding, days, is_dependabot

#: GitHub pauses version updates after this many days without a qualifying action.
PAUSE_DAYS = 90
#: A pull request of a group whose name ends in ``-majors``: major updates left for a hand
#: migration, as devtools' generated Dependabot configuration names them.
MAJORS = re.compile(r"\sthe\s[A-Za-z0-9_-]+-majors\sgroup(\s|$)")
HOLD_LABEL = "hold"

Verdict = Literal["merge", "pending", "failing", "majors", "held", "no_checks"]


def verdict(pull: PullRequest, no_checks: set[str], repo: str, state: str | None = None) -> Verdict:
    """What a daily merge job does with a Dependabot pull request: merge it once green, or leave
    it, and why. A held pull request is never merged, a ``-majors`` group waits for a hand
    migration, and one with no checks at all is not taken for green unless its repository is
    one where no checks are expected. ``state`` is the head commit's CI state when known
    better than the stored one, such as from its runs."""
    state = state if state is not None else pull.check_state
    if HOLD_LABEL in pull.labels:
        return "held"
    if MAJORS.search(pull.title):
        return "majors"
    if state in {"FAILURE", "ERROR"}:
        return "failing"
    if state in {"PENDING", "EXPECTED"}:
        return "pending"
    if state is None and repo not in no_checks:
        return "no_checks"
    return "merge"


def no_checks_repos(params: dict[str, Any]) -> set[str]:
    """The repositories, from a comma-separated threshold, where no checks are expected."""
    return {name.strip() for name in params.get("no_checks_repos", "").split(",") if name.strip()}


def _open_dependabot(repo: Repo) -> list[PullRequest]:
    return [pull for pull in repo.pull_requests if is_dependabot(pull.author)]


def _watched(repo: Repo, params: dict[str, Any]) -> bool:
    """Whether a rule looks at a repository: not archived, and a fork only when ``forks`` is
    set, since a fork's Dependabot pull requests are usually left to its upstream."""
    return not repo.archived and (params["forks"] or not repo.fork)


def pause(ctx: Context, params: dict[str, Any]) -> list[Finding]:
    """How close each repository is to GitHub pausing Dependabot's version updates.

    GitHub pauses them once a Dependabot pull request has been open for 90 days with no
    qualifying action in that time, the commonest being merging or closing one of its pull
    requests. The quiet time is the shorter of the oldest open pull request's age and the time
    since one was last closed: a warning from ``warn_days``, urgent from ``urgent_days``. Forks
    only with ``forks``.
    """
    found = []
    for repo in ctx.repos:
        pulls = _open_dependabot(repo)
        if not _watched(repo, params) or not pulls:
            continue
        oldest = min(pull.created_at for pull in pulls)
        quiet = days(ctx.now - max(oldest, repo.dependabot_closed_at or oldest))
        if quiet < params["warn_days"]:
            continue
        left = PAUSE_DAYS - quiet
        severity = "urgent" if quiet >= params["urgent_days"] else "warn"
        title = (
            "Dependabot's version updates are paused"
            if left <= 0
            else f"Dependabot pauses version updates in {left} days"
        )
        found.append(
            Finding(
                key=f"dependabot_pause:{repo.name}",
                rule="rule.dependabot_pause",
                severity=severity,
                repo=repo.name,
                title=title,
                detail=(
                    f"No Dependabot pull request has been merged or closed for {quiet} days. "
                    "Merge or close one to restart the clock."
                ),
                url=f"{repo.url}/pulls/app%2Fdependabot",
            )
        )
    return found


#: What each verdict that leaves a pull request open means, for its finding.
STUCK = {
    "held": "is held by its hold label",
    "majors": "is a major update left for a hand migration",
    "failing": "has failing checks",
    "pending": "has had checks running for days",
    "no_checks": "has no checks, so it is never merged",
}


def stuck(ctx: Context, params: dict[str, Any]) -> list[Finding]:
    """Warnings for the Dependabot pull requests a daily merge job will not merge: held,
    ``-majors``, failing, pending for ``pending_days``, or without checks where some are
    expected. Forks only with ``forks``."""
    found = []
    expected_none = no_checks_repos(params)
    for repo in ctx.repos:
        if not _watched(repo, params):
            continue
        for pull in _open_dependabot(repo):
            state = effective(pull.check_state, repo.id, pull.head_sha, ctx.runs)
            outcome = verdict(pull, expected_none, repo.name, state)
            if outcome == "merge":
                continue
            if outcome == "pending" and days(ctx.now - pull.created_at) < params["pending_days"]:
                continue
            found.append(
                Finding(
                    key=f"dependabot_stuck:{repo.name}#{pull.number}",
                    rule="rule.dependabot_stuck",
                    severity="warn",
                    repo=repo.name,
                    title=f"#{pull.number} {STUCK[outcome]}",
                    detail=pull.title,
                    url=pull.url,
                )
            )
    return found
