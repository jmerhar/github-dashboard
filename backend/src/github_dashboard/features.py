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


FEATURES: tuple[Feature, ...] = (Feature("page.repos", "page", jobs=("repos",)),)

BY_KEY = {feature.key: feature for feature in FEATURES}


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
    """The collector jobs some enabled feature reads from."""
    return {job for state in states.values() if state.enabled for job in state.feature.jobs}
