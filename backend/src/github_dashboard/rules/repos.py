"""Repositories as a whole."""

from __future__ import annotations

from typing import Any

from . import Context, Finding, days


def idle(ctx: Context, params: dict[str, Any]) -> list[Finding]:
    """For information: a repository not pushed to for ``days`` or longer that is not archived,
    which might want archiving."""
    found = []
    for repo in ctx.repos:
        if repo.archived:
            continue
        idle_days = days(ctx.now - (repo.pushed_at or repo.created_at))
        if idle_days >= params["days"]:
            found.append(
                Finding(
                    key=f"idle:{repo.name}",
                    rule="rule.idle_repos",
                    severity="info",
                    repo=repo.name,
                    title=f"No push for {idle_days // 365} years"
                    if idle_days >= 730
                    else f"No push for {idle_days} days",
                    detail="Archive it if it is finished, or push to keep its Dependabot alerts.",
                    url=f"{repo.url}/settings",
                )
            )
    return found
