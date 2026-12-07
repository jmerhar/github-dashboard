"""The ``repos`` job: repositories and their open pull requests, from GitHub's GraphQL API."""

import json

import pytest
from fakes import FakeGitHub, pull_node, repo_node, repos_page
from sqlalchemy import select

from github_dashboard.collect.repos import IncompleteAnswer, OwnerNotFound
from github_dashboard.models import PullRequest, Repo


async def repos(app) -> dict[str, Repo]:
    async with app.state.services.sessionmaker() as db:
        rows = await db.execute(select(Repo))
        return {repo.name: repo for repo in rows.scalars()}


async def pulls(app) -> list[tuple[str, int]]:
    async with app.state.services.sessionmaker() as db:
        rows = await db.execute(select(Repo.name, PullRequest.number).join(PullRequest.repo))
        return sorted(rows.all())


async def test_every_page_of_repositories_is_stored(app, github: FakeGitHub) -> None:
    github.queue_graphql(
        repos_page([repo_node("alpha")], cursor="c1"),
        repos_page([repo_node("beta", pullRequests={"nodes": [pull_node(4)]})]),
    )

    assert await app.state.services.collector.run("repos")

    stored = await repos(app)
    assert sorted(stored) == ["alpha", "beta"]
    alpha = stored["alpha"]
    assert (alpha.ci_state, alpha.default_branch, alpha.release_tag) == (
        "SUCCESS",
        "main",
        "v1.2.0",
    )
    assert alpha.pushed_at.isoformat() == "2026-11-20T12:00:00+00:00"
    assert alpha.open_issues == 2
    assert await pulls(app) == [("beta", 4)]
    sent = [json.loads(request.content)["variables"] for request in github.requests]
    pages = [(v["owner"], v["after"]) for v in sent if "owner" in v]
    assert pages == [("octo", None), ("octo", "c1")]


async def test_the_last_closed_dependabot_pull_request_is_kept(app, github: FakeGitHub) -> None:
    github.closed_dependabot = [
        ("alpha", "2026-11-01T10:00:00Z"),
        ("alpha", "2026-11-05T10:00:00Z"),
        ("alpha", "2026-11-03T10:00:00Z"),
        ("elsewhere", "2026-11-04T10:00:00Z"),
    ]
    github.queue_graphql(repos_page([repo_node("alpha"), repo_node("beta")]))

    await app.state.services.collector.run("repos")

    stored = await repos(app)
    assert stored["alpha"].dependabot_closed_at.isoformat() == "2026-11-05T10:00:00+00:00"
    assert stored["beta"].dependabot_closed_at is None
    query = [r for r in github.requests if b"search(" in r.content][0]
    assert "author:app/dependabot user:octo" in json.loads(query.content)["variables"]["q"]


async def test_closed_pull_requests_of_other_owners_and_blanks_are_skipped(app, github) -> None:
    from github_dashboard.collect import repos as job

    github.closed_nodes = [
        None,
        {"closedAt": "2026-11-01T10:00:00Z", "repository": {"name": "a", "owner": {"login": "x"}}},
        {"closedAt": None, "repository": {"name": "b", "owner": {"login": "OCTO"}}},
    ]

    assert await job.fetch_dependabot_closed(app.state.services.collector.github, "octo") == {}


async def test_a_pull_request_keeps_its_author_labels_and_checks(app, github: FakeGitHub) -> None:
    pull = pull_node(9, author="someone", isDraft=True)
    github.queue_graphql(repos_page([repo_node("a", pullRequests={"nodes": [pull]})]))

    await app.state.services.collector.run("repos")

    async with app.state.services.sessionmaker() as db:
        stored = (await db.execute(select(PullRequest))).scalar_one()
    assert (stored.author, stored.author_is_bot, stored.draft) == ("someone", False, True)
    assert (stored.labels, stored.check_state) == (["dependencies"], "PENDING")


async def test_empty_and_unchecked_repositories_are_stored_with_blanks(
    app, github: FakeGitHub
) -> None:
    empty = repo_node(
        "empty", pushedAt=None, defaultBranchRef=None, latestRelease=None, primaryLanguage=None
    )
    unchecked = repo_node("unchecked", parent={"nameWithOwner": "up/stream"}, isFork=True)
    unchecked["defaultBranchRef"]["target"]["statusCheckRollup"] = None
    lone = pull_node(1, commits={"nodes": []})
    lone["author"] = None
    unchecked["pullRequests"] = {"nodes": [lone]}
    github.queue_graphql(repos_page([empty, unchecked]))

    await app.state.services.collector.run("repos")

    stored = await repos(app)
    assert (stored["empty"].pushed_at, stored["empty"].head_sha, stored["empty"].language) == (
        None,
        None,
        None,
    )
    assert (stored["unchecked"].ci_state, stored["unchecked"].parent) == (None, "up/stream")
    async with app.state.services.sessionmaker() as db:
        pull = (await db.execute(select(PullRequest))).scalar_one()
    assert (pull.author, pull.check_state) == (None, None)


async def test_a_second_sync_renames_replaces_and_removes(app, github: FakeGitHub) -> None:
    github.queue_graphql(
        repos_page(
            [
                repo_node("old-name", database_id=1, pullRequests={"nodes": [pull_node(1)]}),
                repo_node("deleted", database_id=2),
            ]
        ),
        repos_page([repo_node("new-name", database_id=1, pullRequests={"nodes": [pull_node(2)]})]),
    )
    collector = app.state.services.collector
    await collector.run("repos")
    first_id = (await repos(app))["old-name"].id

    await collector.run("repos")

    stored = await repos(app)
    assert list(stored) == ["new-name"]
    assert stored["new-name"].id == first_id
    assert await pulls(app) == [("new-name", 2)]


async def test_an_unknown_owner_fails_the_job(app, github: FakeGitHub) -> None:
    github.queue_graphql({"repositoryOwner": None})

    assert not await app.state.services.collector.run("repos")


async def test_an_answer_missing_a_repository_stores_nothing(app, github: FakeGitHub) -> None:
    github.queue_graphql(repos_page([repo_node("kept")]), repos_page([repo_node("x"), None]))
    collector = app.state.services.collector
    await collector.run("repos")

    assert not await collector.run("repos")

    assert list(await repos(app)) == ["kept"]


@pytest.mark.parametrize(
    ("answer", "error"),
    [({"repositoryOwner": None}, OwnerNotFound), (repos_page([None]), IncompleteAnswer)],
)
async def test_fetch_raises_what_went_wrong(app, github: FakeGitHub, answer, error) -> None:
    from github_dashboard.collect import repos as job

    github.queue_graphql(answer)

    with pytest.raises(error):
        await job.fetch(app.state.services.collector.github, "octo")
