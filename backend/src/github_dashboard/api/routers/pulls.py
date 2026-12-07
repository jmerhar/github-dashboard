"""The PRs page: every open pull request, by who it waits on."""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ... import features
from ...ci_state import effective
from ...models import Repo, WorkflowRun
from ...rules import is_dependabot
from ...rules.dependabot import no_checks_repos, verdict
from ..deps import DbDep, ServicesDep, get_session, require_feature
from ..schemas import PullOut

router = APIRouter(
    prefix="/pulls",
    tags=["pulls"],
    # A login first, then the page's switch.
    dependencies=[Depends(get_session), Depends(require_feature("page.pulls"))],
)


@router.get("")
async def list_pulls(db: DbDep, services: ServicesDep) -> list[PullOut]:
    """Every open pull request of a repository that is not archived, the oldest first."""
    owner = (services.settings.github_owner or "").lower()
    expected_none = no_checks_repos((await features.load(db))["rule.dependabot_stuck"].params)
    rows = await db.execute(
        select(Repo).where(Repo.archived.is_(False)).options(selectinload(Repo.pull_requests))
    )
    repos = list(rows.scalars())
    unchecked = [p.head_sha for r in repos for p in r.pull_requests if p.check_state is None]
    runs = (
        list(
            (
                await db.execute(select(WorkflowRun).where(WorkflowRun.head_sha.in_(unchecked)))
            ).scalars()
        )
        if unchecked
        else []
    )
    pulls = []
    for repo in repos:
        for pull in repo.pull_requests:
            state = effective(pull.check_state, repo.id, pull.head_sha, runs)
            dependabot = is_dependabot(pull.author)
            if dependabot:
                group = "dependabot"
            elif (pull.author or "").lower() == owner:
                group = "mine"
            elif pull.author_is_bot:
                group = "bot"
            else:
                group = "review"
            pulls.append(
                PullOut(
                    repo=repo.name,
                    number=pull.number,
                    title=pull.title,
                    url=pull.url,
                    author=pull.author,
                    draft=pull.draft,
                    labels=pull.labels,
                    check_state=state,
                    created_at=pull.created_at,
                    updated_at=pull.updated_at,
                    group=group,
                    fork=repo.fork,
                    verdict=verdict(pull, expected_none, repo.name, state) if dependabot else None,
                )
            )
    return sorted(pulls, key=lambda pull: (pull.created_at, pull.repo, pull.number))
