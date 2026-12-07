"""The ``repos`` job: every repository of the owner, its default branch's checks and its open
pull requests, in one paged GraphQL query.

The combined check state comes from GraphQL's ``statusCheckRollup``, which folds check runs and
commit statuses into one verdict and needs no Checks permission, which fine-grained tokens on
personal accounts are not offered.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..github.client import GitHub
from ..models import ExternalPull, PullRequest, Repo, utcnow

#: Repositories per page; each costs about one point of the GraphQL rate limit.
PAGE_SIZE = 25
#: Open pull requests read per repository; more than this are rare enough to leave out.
PULLS_PER_REPO = 50

QUERY = """
query($owner: String!, $after: String, $first: Int!, $pulls: Int!) {
  repositoryOwner(login: $owner) {
    repositories(first: $first, after: $after, ownerAffiliations: [OWNER],
                 orderBy: {field: NAME, direction: ASC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        databaseId name url description isPrivate isFork isArchived
        createdAt pushedAt stargazerCount
        primaryLanguage { name }
        parent { nameWithOwner }
        issues(states: OPEN) { totalCount }
        latestRelease { tagName publishedAt }
        defaultBranchRef {
          name
          target { ... on Commit { oid committedDate statusCheckRollup { state } } }
        }
        pullRequests(states: OPEN, first: $pulls, orderBy: {field: CREATED_AT, direction: ASC}) {
          nodes {
            number title url isDraft createdAt updatedAt headRefOid
            author { __typename login }
            labels(first: 20) { nodes { name } }
            commits(last: 1) { nodes { commit { statusCheckRollup { state } } } }
          }
        }
      }
    }
  }
}
"""


#: The Dependabot pull requests merged or closed most recently, across the owner's repositories.
CLOSED_DEPENDABOT = """
query($q: String!) {
  search(query: $q, type: ISSUE, first: 100) {
    nodes { ... on PullRequest { closedAt repository { name owner { login } } } }
  }
}
"""


#: The owner's open pull requests on repositories they do not own.
EXTERNAL = """
query($q: String!) {
  search(query: $q, type: ISSUE, first: 100) {
    nodes {
      ... on PullRequest {
        number title url isDraft createdAt updatedAt reviewDecision
        repository { nameWithOwner }
        commits(last: 1) { nodes { commit { statusCheckRollup { state } } } }
      }
    }
  }
}
"""


class OwnerNotFound(Exception):
    """GitHub knows no account or organisation by the configured name."""


class IncompleteAnswer(Exception):
    """An answer with a repository missing, which must not be stored as the whole list."""


async def fetch(github: GitHub, owner: str) -> list[dict[str, Any]]:
    """Every repository node of ``owner``, page by page."""
    nodes: list[dict[str, Any]] = []
    after = None
    while True:
        data = await github.graphql(
            QUERY, {"owner": owner, "after": after, "first": PAGE_SIZE, "pulls": PULLS_PER_REPO}
        )
        if data["repositoryOwner"] is None:
            raise OwnerNotFound(f"no GitHub account or organisation named {owner!r}")
        page = data["repositoryOwner"]["repositories"]
        if any(node is None for node in page["nodes"]):
            # A repository GitHub would not describe; storing the rest would delete it.
            raise IncompleteAnswer("GitHub left a repository out of its answer")
        nodes.extend(page["nodes"])
        if not page["pageInfo"]["hasNextPage"]:
            return nodes
        after = page["pageInfo"]["endCursor"]


async def fetch_dependabot_closed(github: GitHub, owner: str) -> dict[str, datetime]:
    """When a Dependabot pull request was last merged or closed in each repository, among the
    hundred most recently updated; a repository with none among them is left out."""
    query = f"is:pr is:closed author:app/dependabot user:{owner} sort:updated-desc"
    data = await github.graphql(CLOSED_DEPENDABOT, {"q": query})
    closed: dict[str, datetime] = {}
    for node in data["search"]["nodes"]:
        if not node or node["repository"]["owner"]["login"].lower() != owner.lower():
            continue
        name, at = node["repository"]["name"], _time(node["closedAt"])
        if at is not None and (name not in closed or at > closed[name]):
            closed[name] = at
    return closed


async def fetch_external(github: GitHub, owner: str) -> list[dict[str, Any]]:
    """The owner's open pull requests on others' repositories that are not archived."""
    query = f"is:pr is:open author:{owner} -user:{owner} archived:false"
    data = await github.graphql(EXTERNAL, {"q": query})
    return [node for node in data["search"]["nodes"] if node]


async def store_external(db: AsyncSession, nodes: list[dict[str, Any]]) -> None:
    """Replace the stored pull requests on others' repositories with ``nodes``."""
    await db.execute(delete(ExternalPull))
    for node in nodes:
        commits = node["commits"]["nodes"]
        db.add(
            ExternalPull(
                repo=node["repository"]["nameWithOwner"],
                number=node["number"],
                title=node["title"],
                url=node["url"],
                draft=node["isDraft"],
                review=node["reviewDecision"],
                check_state=_rollup(commits[0]["commit"]) if commits else None,
                created_at=_time(node["createdAt"]),
                updated_at=_time(node["updatedAt"]),
            )
        )


async def store(
    db: AsyncSession, nodes: list[dict[str, Any]], dependabot_closed: dict[str, datetime]
) -> None:
    """Make the stored repositories and pull requests match ``nodes``.

    Repositories are matched by GitHub's id, so a rename keeps its history; one no longer listed
    (deleted, transferred) is removed with its pull requests first, and the names of those kept
    are set aside before any is written, so a new repository may take a deleted or renamed one's
    name. A Dependabot close date is only ever moved later: one that fell out of the search's
    hundred is still the latest known.
    """
    existing = {repo.github_id: repo for repo in (await db.execute(select(Repo))).scalars()}
    listed = {node["databaseId"] for node in nodes}
    for github_id, repo in list(existing.items()):
        if github_id not in listed:
            await db.delete(repo)
            del existing[github_id]
    for repo in existing.values():
        # GitHub allows no "~" in a repository's name, so this cannot clash with a real one.
        repo.name = f"~{repo.github_id}"
    await db.flush()
    now = utcnow()
    for node in nodes:
        repo = existing.get(node["databaseId"]) or Repo(github_id=node["databaseId"])
        known = repo.dependabot_closed_at
        _fill(repo, node)
        fetched = dependabot_closed.get(node["name"])
        repo.dependabot_closed_at = max(filter(None, (known, fetched)), default=None)
        repo.synced_at = now
        db.add(repo)
        await db.flush()
        await db.execute(delete(PullRequest).where(PullRequest.repo_id == repo.id))
        db.add_all(_pull(repo.id, pull) for pull in node["pullRequests"]["nodes"])


def _fill(repo: Repo, node: dict[str, Any]) -> None:
    """Copy one repository node onto its row."""
    branch = node["defaultBranchRef"]
    commit = (branch or {}).get("target") or {}
    release = node["latestRelease"] or {}
    repo.name = node["name"]
    repo.url = node["url"]
    repo.description = node["description"]
    repo.private = node["isPrivate"]
    repo.fork = node["isFork"]
    repo.archived = node["isArchived"]
    repo.parent = (node["parent"] or {}).get("nameWithOwner")
    repo.language = (node["primaryLanguage"] or {}).get("name")
    repo.stars = node["stargazerCount"]
    repo.open_issues = node["issues"]["totalCount"]
    repo.created_at = _time(node["createdAt"])
    repo.pushed_at = _time(node["pushedAt"])
    repo.default_branch = branch["name"] if branch else None
    repo.head_sha = commit.get("oid")
    repo.head_at = _time(commit.get("committedDate"))
    repo.ci_state = _rollup(commit)
    repo.release_tag = release.get("tagName")
    repo.release_at = _time(release.get("publishedAt"))


def _pull(repo_id: int, node: dict[str, Any]) -> PullRequest:
    """One open pull request node as a row."""
    author = node["author"] or {}
    commits = node["commits"]["nodes"]
    return PullRequest(
        repo_id=repo_id,
        number=node["number"],
        title=node["title"],
        url=node["url"],
        author=author.get("login"),
        author_is_bot=author.get("__typename") == "Bot",
        draft=node["isDraft"],
        labels=[label["name"] for label in node["labels"]["nodes"]],
        head_sha=node["headRefOid"],
        check_state=_rollup(commits[0]["commit"]) if commits else None,
        created_at=_time(node["createdAt"]),
        updated_at=_time(node["updatedAt"]),
    )


def _rollup(commit: dict[str, Any]) -> str | None:
    """A commit's combined check state, or None when it has no checks at all."""
    rollup = commit.get("statusCheckRollup")
    return rollup["state"] if rollup else None


def _time(value: str | None) -> datetime | None:
    """A GitHub timestamp (ISO 8601, ending in Z) as an aware datetime."""
    return datetime.fromisoformat(value) if value else None
