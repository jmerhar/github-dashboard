"""The PRs page: every open pull request, by who it waits on."""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ... import features
from ...ci_state import effective
from ...models import ExternalPull, Repo, WorkflowRun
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


#: The order the actions are listed in: what waits on the owner first.
ACTIONS = ("attention", "waiting", "automatic")
#: What each verdict of the merge job asks of the owner.
VERDICTS = {
    "merge": ("automatic", "auto_merge"),
    "pending": ("waiting", "checks_running"),
    "failing": ("attention", "fix_checks"),
    "majors": ("attention", "migrate"),
    "held": ("waiting", "held"),
    "no_checks": ("attention", "no_checks"),
}


def external_action(review: str | None, state: str | None, draft: bool) -> tuple[str, str]:
    """What the owner's pull request on someone else's repository waits on: the owner when the
    maintainers asked for changes or its checks fail, else the maintainers."""
    if draft:
        return "waiting", "draft"
    if review == "CHANGES_REQUESTED":
        return "attention", "changes_requested"
    if state in {"FAILURE", "ERROR"}:
        return "attention", "fix_checks"
    return "waiting", "approved" if review == "APPROVED" else "awaiting_review"


def action(
    group: str, state: str | None, draft: bool, outcome: str | None, fork: bool
) -> tuple[str, str]:
    """Whether a pull request waits on the owner, on something else, or on nothing, and why.

    Dependabot's follow the merge job's verdict, except in a fork, which the merge job leaves to
    its upstream. Anyone else's waits on the owner's review, the owner's own on fixing or
    merging it, unless it is a draft or its checks are still running.
    """
    if group == "dependabot":
        return ("waiting", "fork") if fork else VERDICTS[outcome or "merge"]
    if draft:
        return "waiting", "draft"
    if state in {"PENDING", "EXPECTED"}:
        return "waiting", "checks_running"
    if group in {"mine", "bot"} and state in {"FAILURE", "ERROR"}:
        return "attention", "fix_checks"
    return "attention", "ready" if group == "mine" else "review"


@router.get("")
async def list_pulls(db: DbDep, services: ServicesDep) -> list[PullOut]:
    """Every open pull request of a repository that is not archived, and the owner's on others'
    repositories: those waiting on the owner first, then those waiting on something else, then
    those the merge job will merge; the oldest first within each."""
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
            outcome = verdict(pull, expected_none, repo.name, state) if dependabot else None
            todo, reason = action(group, state, pull.draft, outcome, repo.fork)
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
                    verdict=outcome,
                    action=todo,
                    reason=reason,
                )
            )
    for pull in (await db.execute(select(ExternalPull))).scalars():
        todo, reason = external_action(pull.review, pull.check_state, pull.draft)
        pulls.append(
            PullOut(
                repo=pull.repo,
                number=pull.number,
                title=pull.title,
                url=pull.url,
                author=services.settings.github_owner,
                draft=pull.draft,
                labels=[],
                check_state=pull.check_state,
                created_at=pull.created_at,
                updated_at=pull.updated_at,
                group="elsewhere",
                fork=False,
                verdict=None,
                action=todo,
                reason=reason,
            )
        )
    return sorted(
        pulls,
        key=lambda pull: (ACTIONS.index(pull.action), pull.created_at, pull.repo, pull.number),
    )
