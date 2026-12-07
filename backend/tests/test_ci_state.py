"""A commit's CI state from its runs, where GitHub's combined state has nothing to say."""

from datetime import UTC, datetime, timedelta

import pytest
from fakes import FakeGitHub, pull_node, reply, repo_node, repos_page, run_item

from github_dashboard.ci_state import effective, from_runs
from github_dashboard.models import WorkflowRun

T = datetime(2026, 12, 7, 10, tzinfo=UTC)


def run(
    workflow=1, *, event="push", status="completed", conclusion="success", at=0, repo=1, sha="s"
):
    return WorkflowRun(
        workflow_github_id=workflow,
        event=event,
        status=status,
        conclusion=conclusion,
        created_at=T + timedelta(minutes=at),
        repo_id=repo,
        head_sha=sha,
    )


@pytest.mark.parametrize(
    ("runs", "state"),
    [
        ([], None),
        ([run()], "SUCCESS"),
        ([run(conclusion="startup_failure")], "FAILURE"),
        ([run(conclusion="failure"), run(2)], "FAILURE"),
        ([run(conclusion="failure", at=0), run(conclusion="success", at=5)], "SUCCESS"),
        ([run(conclusion="success", at=5), run(conclusion="failure", at=0)], "SUCCESS"),
        (
            [run(conclusion="startup_failure"), run(status="queued", conclusion=None, at=-5)],
            "PENDING",
        ),
        ([run(conclusion="cancelled")], None),
        (
            [
                run(event="schedule", conclusion="failure"),
                run(event="dynamic", conclusion="failure"),
            ],
            None,
        ),
        ([run(event="dynamic", conclusion="failure"), run(2, event="pull_request")], "SUCCESS"),
    ],
)
def test_runs_add_up_to_a_state(runs, state) -> None:
    assert from_runs(runs) == state


def test_the_combined_state_wins_and_runs_must_match_the_commit() -> None:
    runs = [
        run(conclusion="failure"),
        run(conclusion="failure", repo=2),
        run(conclusion="failure", sha="other"),
    ]
    assert effective("SUCCESS", 1, "s", runs) == "SUCCESS"
    assert effective(None, 1, None, runs) is None
    assert effective(None, 1, "s", runs[:1]) == "FAILURE"
    assert effective(None, 3, "s", runs) is None


async def test_the_pages_and_rules_read_runs_for_commits_without_checks(
    client, user, app, github: FakeGitHub, sender
) -> None:
    head = repo_node("app", pullRequests={"nodes": [pull_node(7, commits={"nodes": []})]})
    head["defaultBranchRef"]["target"]["statusCheckRollup"] = None
    github.queue_graphql(repos_page([head, repo_node("green")]))
    github.on(
        "GET",
        "/repos/octo/app/actions/runs",
        reply(
            200,
            {
                "workflow_runs": [
                    run_item(
                        1, head_sha="a" * 40, conclusion="startup_failure", run_started_at=None
                    ),
                    run_item(
                        2, head_sha="b" * 40, conclusion="failure", head_branch="dependabot/x"
                    ),
                ]
            },
        ),
    )
    github.on("GET", "/repos/octo/green/actions/runs", reply(200, {"workflow_runs": []}))
    github.on("GET", "/repos/octo/app/actions/runs/2/jobs", reply(200, {"jobs": []}))
    github.on("GET", "/repos/octo/app/actions/runs/1/jobs", reply(200, {"jobs": []}))
    collector = app.state.services.collector
    assert await collector.run("repos") and await collector.run("runs")

    states = {row["name"]: row["ci_state"] for row in (await client.get("/api/repos")).json()}
    assert states == {"app": "FAILURE", "green": "SUCCESS"}
    (pull,) = (await client.get("/api/pulls")).json()
    assert (pull["check_state"], pull["verdict"]) == ("FAILURE", "failing")

    assert await collector.run("findings")
    titles = [sent.title for sent in sender.sent]
    assert titles == ["GitHub Dashboard: app: CI is failing on main"]
