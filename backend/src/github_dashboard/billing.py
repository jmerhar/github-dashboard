"""GitHub Actions' bill for the month so far, worked out as GitHub works it out.

The usage GitHub reports is a line per day, product and repository, with the price per unit, the
gross amount, what was discounted and what is charged. Minutes in public repositories are free;
those in private ones count against the plan's included minutes, a runner's minute weighing
what its price is to Linux's (a macOS minute is about ten Linux minutes). Storage is reported in
gigabyte-hours, whose average over the month so far is the storage that counts against the
included storage.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import datetime

from .models import UsageItem

#: Linux's price per minute, for weighing other runners when the usage has no Linux line.
LINUX_PRICE = 0.006


@dataclass(frozen=True)
class RunnerUse:
    """One kind of runner's minutes this month."""

    sku: str
    minutes: float
    #: Private repositories' minutes, weighed in Linux minutes.
    billable: float


@dataclass(frozen=True)
class Month:
    """The month so far, and where it is heading."""

    month: str
    days_elapsed: float
    days_in_month: int
    runners: list[RunnerUse] = field(default_factory=list)
    #: Weighed private minutes so far, and at this pace by the end of the month.
    billable: float = 0.0
    forecast: float = 0.0
    #: Minutes in public repositories, which are free.
    public_minutes: float = 0.0
    #: Average gigabytes of storage so far.
    storage_gb: float = 0.0
    #: What GitHub charges, and what it would without the allowance and free public use.
    net: float = 0.0
    gross: float = 0.0


def month_key(now: datetime) -> str:
    """The billing month ``now`` falls in, as ``YYYY-MM`` (GitHub bills in UTC months)."""
    return f"{now.year:04d}-{now.month:02d}"


def summarize(items: list[UsageItem], private: set[str], now: datetime) -> Month:
    """The month's bill from its usage lines; a line without a repository counts as private."""
    days = calendar.monthrange(now.year, now.month)[1]
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    elapsed = max((now - start).total_seconds() / 86400, 1 / 24)
    minutes = [item for item in items if item.unit.lower() == "minutes"]
    linux = next((i.price for i in minutes if i.sku.lower() == "actions linux"), LINUX_PRICE)
    by_runner: dict[str, list[float]] = {}
    public = 0.0
    for item in minutes:
        counted = by_runner.setdefault(item.sku, [0.0, 0.0])
        counted[0] += item.quantity
        if item.repo is None or item.repo in private:
            counted[1] += item.gross / linux if linux else 0.0
        else:
            public += item.quantity
    billable = sum(billed for _, billed in by_runner.values())
    gigabyte_hours = sum(
        item.quantity
        for item in items
        if item.unit.lower() == "gigabytehours" and (item.repo is None or item.repo in private)
    )
    return Month(
        month=month_key(now),
        days_elapsed=round(elapsed, 2),
        days_in_month=days,
        runners=sorted(
            (
                RunnerUse(sku, round(used, 1), round(billed, 1))
                for sku, (used, billed) in by_runner.items()
            ),
            key=lambda use: -use.billable,
        ),
        billable=round(billable, 1),
        forecast=round(billable / elapsed * days, 1),
        public_minutes=round(public, 1),
        storage_gb=round(gigabyte_hours / (elapsed * 24), 3),
        net=round(sum(item.net for item in items), 2),
        gross=round(sum(item.gross for item in items), 2),
    )
