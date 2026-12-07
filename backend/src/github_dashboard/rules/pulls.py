"""Pull requests that wait on the owner: someone else's to review, or the owner's own left
open."""

from __future__ import annotations

from typing import Any

from . import Context, Finding, days


def waiting(ctx: Context, params: dict[str, Any]) -> list[Finding]:
    """A warning for each pull request opened by someone other than the owner or a bot, for
    each of the owner's own open for ``own_days`` or longer, and for each of the owner's on
    someone else's repository that has changes requested or failing checks. Drafts are left
    out."""
    found = []
    owner = ctx.owner.lower()
    for repo in ctx.repos:
        if repo.archived:
            continue
        for pull in repo.pull_requests:
            if pull.draft or pull.author_is_bot:
                continue
            age = days(ctx.now - pull.created_at)
            if (pull.author or "").lower() == owner:
                if age < params["own_days"]:
                    continue
                key, title = (
                    f"pr_own:{repo.name}#{pull.number}",
                    f"Your #{pull.number} has been open {age} days",
                )
            else:
                key, title = (
                    f"pr_review:{repo.name}#{pull.number}",
                    f"#{pull.number} from {pull.author or 'a deleted account'} waits for review",
                )
            found.append(
                Finding(
                    key=key,
                    rule="rule.pull_requests",
                    severity="warn",
                    repo=repo.name,
                    title=title,
                    detail=pull.title,
                    url=pull.url,
                )
            )
    for pull in ctx.external:
        if pull.draft:
            continue
        if pull.review == "CHANGES_REQUESTED":
            title = f"Changes requested on your {pull.repo}#{pull.number}"
        elif pull.check_state in {"FAILURE", "ERROR"}:
            title = f"Checks failing on your {pull.repo}#{pull.number}"
        else:
            continue
        found.append(
            Finding(
                key=f"pr_external:{pull.repo}#{pull.number}",
                rule="rule.pull_requests",
                severity="warn",
                title=title,
                detail=pull.title,
                url=pull.url,
            )
        )
    return found
