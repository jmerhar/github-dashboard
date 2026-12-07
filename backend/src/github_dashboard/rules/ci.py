"""CI on each repository's default branch."""

from __future__ import annotations

from typing import Any

from ..ci_state import effective
from . import Context, Finding

FAILED = {"FAILURE", "ERROR"}


def failing(ctx: Context, _params: dict[str, Any]) -> list[Finding]:
    """Urgent: the default branch's head commit has failing checks, or failing runs where it
    has no checks at all."""
    return [
        Finding(
            key=f"ci_failing:{repo.name}",
            rule="rule.ci_failing",
            severity="urgent",
            repo=repo.name,
            title=f"CI is failing on {repo.default_branch}",
            detail=f"The checks on {repo.default_branch} ({(repo.head_sha or '')[:7]}) failed.",
            url=f"{repo.url}/commits/{repo.default_branch}",
        )
        for repo in ctx.repos
        if not repo.archived
        and effective(repo.ci_state, repo.id, repo.head_sha, ctx.runs) in FAILED
    ]
