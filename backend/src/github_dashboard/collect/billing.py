"""The ``billing`` job: this month's Actions usage, line by line, from GitHub's billing API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from ..billing import month_key
from ..github.client import GitHub
from ..models import UsageItem


async def fetch(github: GitHub, owner: str, now: datetime) -> list[dict[str, Any]]:
    """The usage lines of the month ``now`` falls in."""
    body = await github.get(
        f"/users/{owner}/settings/billing/usage", {"year": now.year, "month": now.month}
    )
    return body.get("usageItems") or []


async def store(db: AsyncSession, lines: list[dict[str, Any]], now: datetime) -> None:
    """Replace the month's stored lines with ``lines``: GitHub revises a day's usage after it."""
    month = month_key(now)
    await db.execute(delete(UsageItem).where(UsageItem.month == month))
    db.add_all(
        UsageItem(
            month=month,
            date=datetime.fromisoformat(line["date"]),
            product=line.get("product") or "",
            sku=line.get("sku") or "",
            unit=line.get("unitType") or "",
            quantity=float(line.get("quantity") or 0),
            price=float(line.get("pricePerUnit") or 0),
            gross=float(line.get("grossAmount") or 0),
            discount=float(line.get("discountAmount") or 0),
            net=float(line.get("netAmount") or 0),
            repo=line.get("repositoryName") or None,
        )
        for line in lines
    )
