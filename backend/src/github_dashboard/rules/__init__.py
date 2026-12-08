"""The rules: what counts as needing attention.

Each rule is a pure function from a :class:`Context`, everything the collector has stored, and
its feature's thresholds to the :class:`Finding` objects it raises. A finding's key is stable
from one round to the next, so the findings table can tell a new problem from one still open,
and one that went away from one never seen.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from ..github.client import RateLimit
from ..models import ExternalPull, Repo, SyncState, UsageItem, Workflow, WorkflowRun

Severity = Literal["urgent", "warn", "info"]
#: The order findings are listed and digested in.
SEVERITIES: tuple[Severity, ...] = ("urgent", "warn", "info")


@dataclass(frozen=True)
class Finding:
    """One thing that needs attention."""

    key: str
    rule: str
    severity: Severity
    title: str
    repo: str | None = None
    detail: str = ""
    url: str | None = None


@dataclass(frozen=True)
class Context:
    """What the rules look at: the stored repositories with their pull requests, how each job
    last went, and what the GitHub client knows about its token."""

    now: datetime
    owner: str
    repos: list[Repo]
    jobs: dict[str, SyncState]
    #: The collector jobs some enabled feature needs.
    needed_jobs: set[str]
    rate: dict[str, RateLimit]
    token_expires_at: datetime | None
    #: Every workflow, each with its repository loaded.
    workflows: list[Workflow] = field(default_factory=list)
    #: The runs of the last 37 days, the longest any rule looks back.
    runs: list[WorkflowRun] = field(default_factory=list)
    #: This month's billing usage.
    usage: list[UsageItem] = field(default_factory=list)
    #: The owner's open pull requests on others' repositories.
    external: list[ExternalPull] = field(default_factory=list)
    #: With a webhook configured, when the collector began waiting for deliveries; None without.
    webhook_since: datetime | None = None
    #: When the newest signed webhook delivery arrived.
    webhook_last: datetime | None = None


Rule = Callable[[Context, dict[str, Any]], list[Finding]]


def days(span: Any) -> int:
    """Whole days in a timedelta."""
    return span.days


def is_dependabot(login: str | None) -> bool:
    """Whether a pull request's author is Dependabot, as GraphQL or REST names it."""
    return (login or "").lower() in {"dependabot", "dependabot[bot]"}


def all_rules() -> dict[str, Rule]:
    """Every rule by the key of the feature that switches it."""
    from . import actions, ci, collector, dependabot, pulls, repos, spend

    return {
        "rule.ci_failing": ci.failing,
        "rule.collector": collector.health,
        "rule.dependabot_pause": dependabot.pause,
        "rule.dependabot_stuck": dependabot.stuck,
        "rule.pull_requests": pulls.waiting,
        "rule.idle_repos": repos.idle,
        "rule.workflow_disabled": actions.disabled,
        "rule.schedule_overdue": actions.overdue,
        "rule.workflow_failing": actions.workflow_failing,
        "rule.ci_slower": actions.slower,
        "rule.flaky": actions.flaky,
        "rule.actions_spend": spend.over,
    }
