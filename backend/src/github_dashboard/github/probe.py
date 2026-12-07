"""``python -m github_dashboard probe``: what the configured tokens can and cannot read.

Each check calls one endpoint the collector relies on, against one of the owner's repositories,
and reports it as:

- ``ok``: answered;
- ``off``: answered that the feature is not in use on that repository (Dependabot alerts
  disabled, no code scanning), which is the repository's state rather than the token's;
- ``denied``: refused, which usually means the token lacks the permission named beside it.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx2

from ..config import Settings
from .client import Forbidden, GitHub, GitHubError, NotFound


@dataclass(frozen=True)
class Check:
    """One endpoint to try, and the token permission it needs."""

    label: str
    path: str
    permission: str


@dataclass(frozen=True)
class Outcome:
    label: str
    result: str
    detail: str


def checks(owner: str, repo: str) -> list[Check]:
    """The endpoints to try, with ``{owner}/{repo}`` filled in."""
    base = f"/repos/{owner}/{repo}"
    return [
        Check("repository", base, "Metadata"),
        Check("contents", f"{base}/contents/", "Contents"),
        Check("pull requests", f"{base}/pulls?per_page=1", "Pull requests"),
        Check("issues", f"{base}/issues?per_page=1", "Issues"),
        Check("workflow runs", f"{base}/actions/runs?per_page=1", "Actions"),
        Check("workflows", f"{base}/actions/workflows", "Actions"),
        Check("caches", f"{base}/actions/caches?per_page=1", "Actions"),
        Check("artifacts", f"{base}/actions/artifacts?per_page=1", "Actions"),
        Check("commit statuses", f"{base}/commits/HEAD/status", "Commit statuses"),
        Check("Dependabot alerts", f"{base}/dependabot/alerts?per_page=1", "Dependabot alerts"),
        Check("alerts enabled", f"{base}/vulnerability-alerts", "Administration"),
        Check("secret scanning", f"{base}/secret-scanning/alerts?per_page=1", "Secret scanning"),
        Check("code scanning", f"{base}/code-scanning/alerts?per_page=1", "Code scanning"),
        Check("billing", f"/users/{owner}/settings/billing/usage/summary", "Plan (account)"),
    ]


#: Messages GitHub answers with when a feature is not in use, rather than not permitted.
_OFF = ("disabled", "no analysis found", "not enabled")


async def probe(github: GitHub, owner: str, repo: str) -> list[Outcome]:
    """Try every check in turn; one failing never stops the others."""
    outcomes = []
    for check in checks(owner, repo):
        try:
            await github.get(check.path)
        except (NotFound, Forbidden) as error:
            off = any(marker in error.message.lower() for marker in _OFF)
            result = "off" if off else "denied"
            detail = error.message if off else f"needs {check.permission}: {error.message}"
            outcomes.append(Outcome(check.label, result, detail))
        except GitHubError as error:
            outcomes.append(Outcome(check.label, "error", str(error)))
        else:
            outcomes.append(Outcome(check.label, "ok", ""))
    return outcomes


async def probe_packages(github: GitHub, owner: str) -> Outcome:
    """Whether the packages token can list the owner's container images."""
    try:
        packages = await github.get(f"/users/{owner}/packages?package_type=container&per_page=100")
    except GitHubError as error:
        return Outcome("container packages", "denied", f"needs read:packages: {error.message}")
    return Outcome("container packages", "ok", f"{len(packages)} visible")


async def run_probe(
    settings: Settings, repo: str | None, transport: httpx2.AsyncBaseTransport | None = None
) -> int:
    """Print what each token can read, against ``repo`` or the owner's most recently pushed
    repository; 1 when anything was denied or nothing is configured, else 0."""
    owner, token = settings.github_owner, settings.github_token
    if not owner or not token:
        print("GITHUB_OWNER and GITHUB_TOKEN (or GITHUB_TOKEN_FILE) must be set")
        return 1
    async with httpx2.AsyncClient(transport=transport) as http:
        github = GitHub(http, token, api_url=settings.github_api_url)
        if repo is None:
            data = await github.graphql(PUSHED_LAST, {"owner": owner})
            repo = data["repositoryOwner"]["repositories"]["nodes"][0]["name"]
        print(f"Checking {owner}/{repo}")
        outcomes = await probe(github, owner, repo)
        if settings.github_packages_token:
            packages = GitHub(http, settings.github_packages_token, api_url=settings.github_api_url)
            outcomes.append(await probe_packages(packages, owner))
        else:
            outcomes.append(Outcome("container packages", "not set", "GITHUB_PACKAGES_TOKEN"))
        for outcome in outcomes:
            print(f"  {outcome.label:<20} {outcome.result:<8} {outcome.detail}")
        if github.token_expires_at:
            print(f"The token expires on {github.token_expires_at:%Y-%m-%d}.")
    return 1 if any(outcome.result == "denied" for outcome in outcomes) else 0


PUSHED_LAST = """
query($owner: String!) {
  repositoryOwner(login: $owner) {
    repositories(first: 1, ownerAffiliations: [OWNER],
                 orderBy: {field: PUSHED_AT, direction: DESC}) {
      nodes { name }
    }
  }
}
"""
