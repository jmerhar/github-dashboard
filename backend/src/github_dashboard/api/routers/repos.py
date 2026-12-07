"""The Repos page: one row per repository."""

from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ...ci_state import effective
from ...models import PullRequest, Repo, WorkflowRun
from ..deps import DbDep, ServicesDep, get_session, require_feature
from ..schemas import PullCounts, RepoOut

router = APIRouter(
    prefix="/repos",
    tags=["repos"],
    # A login first, then the page's switch.
    dependencies=[Depends(get_session), Depends(require_feature("page.repos"))],
)

#: GitHub turns Dependabot alerts off on a repository this long after its last push.
ALERTS_PAUSE_AFTER = timedelta(days=365)
#: The logins Dependabot's pull requests come from, in GraphQL and in REST.
DEPENDABOT = {"dependabot", "dependabot[bot]"}


@router.get("")
async def list_repos(db: DbDep, services: ServicesDep) -> list[RepoOut]:
    """Every repository the last sync saw, by name. A head commit without checks takes its CI
    state from its workflow runs."""
    rows = await db.execute(
        select(Repo).options(selectinload(Repo.pull_requests)).order_by(Repo.name)
    )
    repos = list(rows.scalars())
    unchecked = [repo.head_sha for repo in repos if repo.ci_state is None and repo.head_sha]
    runs = (
        list(
            (
                await db.execute(select(WorkflowRun).where(WorkflowRun.head_sha.in_(unchecked)))
            ).scalars()
        )
        if unchecked
        else []
    )
    owner = (services.settings.github_owner or "").lower()
    return [
        _out(repo, owner, effective(repo.ci_state, repo.id, repo.head_sha, runs)) for repo in repos
    ]


def _out(repo: Repo, owner: str, ci_state: str | None) -> RepoOut:
    """A repository's row, with its pull requests counted and its alerts pause date."""
    return RepoOut(
        name=repo.name,
        url=repo.url,
        description=repo.description,
        private=repo.private,
        fork=repo.fork,
        archived=repo.archived,
        parent=repo.parent,
        language=repo.language,
        stars=repo.stars,
        open_issues=repo.open_issues,
        created_at=repo.created_at,
        pushed_at=repo.pushed_at,
        default_branch=repo.default_branch,
        head_sha=repo.head_sha,
        head_at=repo.head_at,
        ci_state=ci_state,
        release_tag=repo.release_tag,
        release_at=repo.release_at,
        pulls=count_pulls(repo.pull_requests, owner),
        alerts_pause_at=(repo.pushed_at or repo.created_at) + ALERTS_PAUSE_AFTER,
    )


def count_pulls(pulls: list[PullRequest], owner: str) -> PullCounts:
    """Open pull requests by who opened them: Dependabot, the owner, or anyone else."""
    counts = PullCounts()
    for pull in pulls:
        author = (pull.author or "").lower()
        if author in DEPENDABOT:
            counts.dependabot += 1
        elif author == owner:
            counts.mine += 1
        else:
            counts.others += 1
    return counts
