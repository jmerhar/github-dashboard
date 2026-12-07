"""The owner's pull requests on others' repositories, and private repositories' slow jobs."""

import json

import pytest
from fakes import FakeGitHub, external_node, job_item, reply, repo_node, repos_page, run_item

from github_dashboard.api.routers.pulls import external_action


@pytest.mark.parametrize(
    ("review", "state", "draft", "expected"),
    [
        ("CHANGES_REQUESTED", "SUCCESS", False, ("attention", "changes_requested")),
        ("REVIEW_REQUIRED", "FAILURE", False, ("attention", "fix_checks")),
        ("REVIEW_REQUIRED", "SUCCESS", False, ("waiting", "awaiting_review")),
        (None, None, False, ("waiting", "awaiting_review")),
        ("APPROVED", "SUCCESS", False, ("waiting", "approved")),
        ("CHANGES_REQUESTED", "FAILURE", True, ("waiting", "draft")),
    ],
)
def test_each_waits_on_the_owner_or_the_maintainers(review, state, draft, expected) -> None:
    assert external_action(review, state, draft) == expected


async def test_they_are_stored_listed_and_raised(
    client, user, app, github: FakeGitHub, sender
) -> None:
    github.external = [
        external_node("them/tool", 8336, reviewDecision="CHANGES_REQUESTED"),
        external_node("them/lib", 12, commits={"nodes": []}, reviewDecision=None),
        external_node("them/app", 5, isDraft=True, reviewDecision="CHANGES_REQUESTED"),
        external_node(
            "them/red",
            7,
            commits={"nodes": [{"commit": {"statusCheckRollup": {"state": "FAILURE"}}}]},
        ),
        None,
    ]
    github.queue_graphql(repos_page([repo_node("own")]), repos_page([repo_node("own")]))
    collector = app.state.services.collector
    assert await collector.run("repos")
    query = [r for r in github.requests if b"reviewDecision" in r.content][0]
    assert (
        json.loads(query.content)["variables"]["q"]
        == "is:pr is:open author:octo -user:octo archived:false"
    )

    listed = {p["repo"]: p for p in (await client.get("/api/pulls")).json()}
    tool = listed["them/tool"]
    assert (tool["group"], tool["author"], tool["action"], tool["reason"]) == (
        "elsewhere",
        "octo",
        "attention",
        "changes_requested",
    )
    assert listed["them/lib"]["check_state"] is None
    assert listed["them/app"]["reason"] == "draft"

    assert await collector.run("findings")
    titles = sorted(f["title"] for f in (await client.get("/api/findings")).json()["open"])
    assert titles == [
        "Changes requested on your them/tool#8336",
        "Checks failing on your them/red#7",
    ]

    github.external = []
    assert await collector.run("repos")
    assert not [p for p in (await client.get("/api/pulls")).json() if p["group"] == "elsewhere"]


async def test_a_private_repositorys_slow_job_says_so(client, user, app, github) -> None:
    github.queue_graphql(repos_page([repo_node("secret", isPrivate=True)]))
    assert await app.state.services.collector.run("repos")
    github.on(
        "GET",
        "/repos/octo/secret/actions/runs",
        reply(200, {"workflow_runs": [run_item(n) for n in (1, 2, 3)]}),
    )
    for n in (1, 2, 3):
        github.on(
            "GET", f"/repos/octo/secret/actions/runs/{n}/jobs", reply(200, {"jobs": [job_item()]})
        )
    assert await app.state.services.collector.run("runs")

    (slow,) = (await client.get("/api/ci")).json()["slowest_jobs"]
    assert (slow["repo"], slow["private"]) == ("secret", True)
