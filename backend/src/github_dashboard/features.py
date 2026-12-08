"""Every part of the dashboard that can be switched on or off, and what each needs collected.

A feature is a page, a rule that raises findings, or a notification channel. Each has a default
(on unless it says otherwise) and may have thresholds; both can be changed in the interface,
which stores only what differs from the default. The collector runs a job only while some
enabled feature needs it, so switching a page off also stops the polling behind it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Setting

Kind = Literal["page", "rule", "notification"]


@dataclass(frozen=True)
class Feature:
    """Something that can be switched on or off."""

    key: str
    kind: Kind
    #: The collector jobs it reads from.
    jobs: tuple[str, ...] = ()
    default: bool = True
    #: Thresholds and their defaults, such as ``{"days": 30}``.
    params: dict[str, Any] = field(default_factory=dict)
    #: What a rule's findings are about, for the Attention page to label and filter them by:
    #: ``ci``, ``dependabot``, ``pulls``, ``repos``, ``spend`` or ``collector``.
    category: str | None = None


FEATURES: tuple[Feature, ...] = (
    Feature("page.attention", "page", jobs=("repos",)),
    Feature("page.repos", "page", jobs=("repos",)),
    Feature("page.pulls", "page", jobs=("repos",)),
    Feature("page.ci", "page", jobs=("repos", "workflows", "runs", "billing")),
    Feature("rule.ci_failing", "rule", jobs=("repos",), category="ci"),
    Feature(
        "rule.collector",
        "rule",
        params={"stale_minutes": 60, "token_days": 14, "webhook_hours": 24},
        category="collector",
    ),
    Feature(
        "rule.dependabot_pause",
        "rule",
        jobs=("repos",),
        params={"warn_days": 30, "urgent_days": 75, "forks": False},
        category="dependabot",
    ),
    Feature(
        "rule.dependabot_stuck",
        "rule",
        jobs=("repos",),
        params={"pending_days": 2, "no_checks_repos": "", "forks": False},
        category="dependabot",
    ),
    Feature(
        "rule.pull_requests", "rule", jobs=("repos",), params={"own_days": 14}, category="pulls"
    ),
    Feature("rule.idle_repos", "rule", jobs=("repos",), params={"days": 365}, category="repos"),
    Feature(
        "rule.workflow_disabled",
        "rule",
        jobs=("repos", "workflows"),
        params={"forks": False},
        category="ci",
    ),
    Feature(
        "rule.schedule_overdue",
        "rule",
        jobs=("repos", "workflows", "runs"),
        params={"forks": False, "grace_hours": 24},
        category="ci",
    ),
    Feature(
        "rule.schedule_failing",
        "rule",
        jobs=("repos", "workflows", "runs"),
        params={"forks": False, "urgent_runs": 2},
        category="ci",
    ),
    Feature(
        "rule.ci_slower",
        "rule",
        jobs=("repos", "runs"),
        params={"percent": 50, "min_runs": 5},
        category="ci",
    ),
    Feature(
        "rule.flaky",
        "rule",
        jobs=("repos", "runs"),
        params={"days": 30, "reruns": 2},
        category="ci",
    ),
    Feature(
        "rule.actions_spend",
        "rule",
        jobs=("billing",),
        params={"included_minutes": 2000, "included_storage_mb": 500},
        category="spend",
    ),
    Feature("notify.urgent", "notification"),
    Feature("notify.digest", "notification", params={"time": "08:00", "always": False}),
)

BY_KEY = {feature.key: feature for feature in FEATURES}

#: Collector jobs that run whatever is switched on: they act on what the other jobs stored.
ALWAYS = frozenset({"webhook", "findings", "digest", "snapshot"})


@dataclass(frozen=True)
class FeatureState:
    """A feature with its current switch and thresholds."""

    feature: Feature
    enabled: bool
    params: dict[str, Any]


async def load(db: AsyncSession) -> dict[str, FeatureState]:
    """Every feature's state: the stored overrides on top of the defaults.

    A stored threshold the feature no longer has is ignored, so a removed or renamed one cannot
    break the page.
    """
    stored = {row.key: row.value for row in (await db.execute(select(Setting))).scalars()}
    states = {}
    for feature in FEATURES:
        override = stored.get(feature.key, {})
        params = {
            name: override.get("params", {}).get(name, default)
            for name, default in feature.params.items()
        }
        states[feature.key] = FeatureState(
            feature, bool(override.get("enabled", feature.default)), params
        )
    return states


def needed_jobs(states: dict[str, FeatureState]) -> set[str]:
    """The collector jobs that run: those some enabled feature reads from, and the ones that
    always do."""
    wanted = {job for state in states.values() if state.enabled for job in state.feature.jobs}
    return wanted | ALWAYS
