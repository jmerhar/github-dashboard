"""What GitHub Actions costs this month."""

from __future__ import annotations

from typing import Any

from ..billing import summarize
from . import Context, Finding

BILLING_URL = "https://github.com/settings/billing/usage"


def over(ctx: Context, params: dict[str, Any]) -> list[Finding]:
    """Urgent when GitHub is charging for Actions this month; a warning when the private
    repositories' minutes are on course to pass ``included_minutes`` by the month's end, or
    their average storage has passed ``included_storage_mb``."""
    if not ctx.usage:
        return []
    private = {repo.name for repo in ctx.repos if repo.private}
    month = summarize(ctx.usage, private, ctx.now)
    found = []
    if month.net > 0:
        found.append(
            Finding(
                key=f"actions_spend:charged:{month.month}",
                rule="rule.actions_spend",
                severity="urgent",
                title=f"GitHub is charging ${month.net:.2f} for Actions this month",
                detail="Something has run past the plan's included minutes or storage.",
                url=BILLING_URL,
            )
        )
    if month.forecast > params["included_minutes"]:
        found.append(
            Finding(
                key=f"actions_spend:minutes:{month.month}",
                rule="rule.actions_spend",
                severity="warn",
                title=(
                    f"On course for {month.forecast:.0f} of {params['included_minutes']} included "
                    "minutes"
                ),
                detail=(
                    f"{month.billable:.0f} used in {month.days_elapsed:.0f} days, counted in "
                    "Linux minutes."
                ),
                url=BILLING_URL,
            )
        )
    if month.storage_gb * 1000 > params["included_storage_mb"]:
        found.append(
            Finding(
                key=f"actions_spend:storage:{month.month}",
                rule="rule.actions_spend",
                severity="warn",
                title=(
                    f"Actions storage averages {month.storage_gb * 1000:.0f} MB, over the "
                    f"{params['included_storage_mb']} MB included"
                ),
                detail="Artifacts and caches; shorten their retention or delete old ones.",
                url=BILLING_URL,
            )
        )
    return found
