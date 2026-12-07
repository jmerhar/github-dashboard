"""Failures found by an adversarial review, each pinned so it cannot come back."""

import asyncio
from datetime import UTC, datetime, timedelta

import httpx2
import pytest
from fakes import FakeGitHub, pull_node, reply, repo_node, repos_page, run_item
from jigkit.db import session_scope
from sqlalchemy import select

from github_dashboard.collect.actions import _reread_unfinished
from github_dashboard.github.client import CACHE_SIZE, GitHub, GitHubError
from github_dashboard.models import Finding, Repo, Setting, WorkflowRun


async def names(app) -> dict[int, str]:
    async with app.state.services.sessionmaker() as db:
        return {r.github_id: r.name for r in (await db.execute(select(Repo))).scalars()}


async def test_a_new_repository_may_take_a_deleted_or_renamed_ones_name(app, github) -> None:
    collector = app.state.services.collector
    github.queue_graphql(repos_page([repo_node("app", 1), repo_node("tool", 2)]))
    assert await collector.run("repos")
    # "app" deleted and made again; "tool" renamed and a new "tool" made in its place.
    github.queue_graphql(
        repos_page([repo_node("app", 3), repo_node("tool", 4), repo_node("tool-old", 2)])
    )
    assert await collector.run("repos")
    assert await names(app) == {2: "tool-old", 3: "app", 4: "tool"}


async def test_a_known_dependabot_close_is_kept_when_the_search_loses_it(app, github) -> None:
    collector = app.state.services.collector
    github.closed_dependabot = [("app", "2026-12-01T10:00:00Z")]
    github.queue_graphql(repos_page([repo_node("app", 1)]), repos_page([repo_node("app", 1)]))
    await collector.run("repos")
    github.closed_dependabot = []
    await collector.run("repos")
    async with app.state.services.sessionmaker() as db:
        repo = (await db.execute(select(Repo))).scalar_one()
    assert repo.dependabot_closed_at == datetime(2026, 12, 1, 10, tzinfo=UTC)


@pytest.mark.parametrize("value", [0, -1, 100_001, 10**13])
async def test_a_threshold_outside_its_range_is_refused(client, user, value) -> None:
    body = {"enabled": True, "params": {"min_runs": value}}
    response = await client.put("/api/features/rule.ci_slower", json=body)
    assert (response.status_code, response.json()["detail"]) == (422, "invalid")


async def test_the_ci_page_counts_days_across_a_clock_change(client, user, app, settings) -> None:
    import github_dashboard.api.routers.ci as page

    settings.timezone = "Europe/Amsterdam"
    # Half past midnight on 10 April 2026, local time: thirty 24-hour steps back skip 29 March,
    # when the clocks went forward.
    page.utcnow = lambda: datetime(2026, 4, 9, 22, 30, tzinfo=UTC)
    try:
        async with session_scope(app.state.services.sessionmaker) as db:
            repo = Repo(
                github_id=1,
                name="app",
                url="u",
                private=False,
                fork=False,
                archived=False,
                created_at=datetime(2025, 1, 1, tzinfo=UTC),
                stars=0,
            )
            db.add(repo)
            await db.flush()
            db.add(
                WorkflowRun(
                    github_id=9,
                    repo_id=repo.id,
                    workflow_github_id=1,
                    name="CI",
                    event="push",
                    head_sha="s",
                    status="completed",
                    conclusion="success",
                    attempt=1,
                    url="u",
                    created_at=datetime(2026, 3, 29, 9, tzinfo=UTC),
                    updated_at=datetime(2026, 3, 29, 9, 5, tzinfo=UTC),
                )
            )
        days = (await client.get("/api/ci")).json()["per_day"]
    finally:
        page.utcnow = __import__("github_dashboard.models", fromlist=["utcnow"]).utcnow
    dates = [day["date"] for day in days]
    assert dates == sorted(set(dates))
    assert {"date": "2026-03-29", "runs": 1, "failures": 0} in days


async def test_a_slow_notification_does_not_lock_the_database(app, github, settings) -> None:
    sessions = app.state.services.sessionmaker
    wrote = []

    class SlowSender:
        async def send(self, urls, title, body) -> bool:
            # Another writer while the message is out, as an API request would be.
            async with session_scope(sessions) as db:
                db.add(Setting(key="page.ci", value={"enabled": False}))
            wrote.append(True)
            return True

    red = repo_node("red")
    red["defaultBranchRef"]["target"]["statusCheckRollup"] = {"state": "FAILURE"}
    github.queue_graphql(repos_page([red]))
    collector = app.state.services.collector
    collector.sender = SlowSender()
    await collector.run("repos")
    assert await asyncio.wait_for(collector.run("findings"), timeout=3)
    assert wrote == [True]
    async with sessions() as db:
        assert (await db.execute(select(Finding))).scalar_one().notified_at is not None


async def test_a_growing_severity_ends_a_snooze(app) -> None:
    from github_dashboard.findings import record
    from github_dashboard.rules import Finding as Found

    now = datetime(2026, 12, 7, tzinfo=UTC)
    async with session_scope(app.state.services.sessionmaker) as db:
        await record(db, [Found(key="k", rule="r", severity="warn", title="t")], now)
        row = (await db.execute(select(Finding))).scalar_one()
        row.snoozed_until = now + timedelta(days=7)
    async with session_scope(app.state.services.sessionmaker) as db:
        await record(db, [Found(key="k", rule="r", severity="urgent", title="t")], now)
    async with app.state.services.sessionmaker() as db:
        assert (await db.execute(select(Finding))).scalar_one().snoozed_until is None


class TestStaleRuns:
    async def test_an_unfinished_run_older_than_the_window_is_read_again(self, app, github) -> None:
        github.queue_graphql(repos_page([repo_node("app", pullRequests={"nodes": [pull_node(1)]})]))
        collector = app.state.services.collector
        await collector.run("repos")
        from github_dashboard.models import utcnow

        now = utcnow()
        old = (now - timedelta(days=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        new = (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        github.on(
            "GET",
            "/repos/octo/app/actions/runs",
            reply(
                200,
                {
                    "workflow_runs": [
                        run_item(
                            1, status="queued", conclusion=None, created_at=old, run_started_at=None
                        ),
                        run_item(2, created_at=new),
                    ]
                },
            ),
        )
        github.on("GET", "/repos/octo/app/actions/runs/2/jobs", reply(200, {"jobs": []}))
        await collector.run("runs")
        # The next list starts two days before the newest run, leaving the queued one out.
        github.on("GET", "/repos/octo/app/actions/runs", reply(200, {"workflow_runs": []}))
        github.on(
            "GET",
            "/repos/octo/app/actions/runs/1",
            reply(200, run_item(1, conclusion="cancelled", created_at=old)),
        )
        github.on("GET", "/repos/octo/app/actions/runs/1/jobs", reply(200, {"jobs": []}))
        assert await collector.run("runs")
        async with app.state.services.sessionmaker() as db:
            run = (
                await db.execute(select(WorkflowRun).where(WorkflowRun.github_id == 1))
            ).scalar_one()
        assert (run.status, run.conclusion) == ("completed", "cancelled")

    async def test_a_vanished_or_unreadable_one_is_dropped_or_reported(self, app, github) -> None:
        github.queue_graphql(repos_page([repo_node("app")]))
        await app.state.services.collector.run("repos")
        from github_dashboard.models import utcnow

        now = utcnow()
        async with session_scope(app.state.services.sessionmaker) as db:
            repo = (await db.execute(select(Repo))).scalar_one()
            for github_id in (1, 2):
                db.add(
                    WorkflowRun(
                        github_id=github_id,
                        repo_id=repo.id,
                        workflow_github_id=1,
                        name="CI",
                        event="push",
                        head_sha="s",
                        status="queued",
                        attempt=1,
                        url="u",
                        created_at=now - timedelta(days=9),
                        updated_at=now - timedelta(days=9),
                    )
                )
            repo_id = repo.id
        github.on("GET", "/repos/octo/app/actions/runs/1", reply(404, {"message": "Not Found"}))
        github.on("GET", "/repos/octo/app/actions/runs/2", reply(502, {"message": "Bad"}))
        collector = app.state.services.collector
        with pytest.raises(GitHubError):
            await _reread_unfinished(
                collector.github,
                app.state.services.sessionmaker,
                "octo",
                repo_id,
                "app",
                now - timedelta(days=2),
                now,
            )
        async with app.state.services.sessionmaker() as db:
            left = [r.github_id for r in (await db.execute(select(WorkflowRun))).scalars()]
        assert left == [2]
        # Once a newer run is stored, the next round's window moves past run 2, so the job reads
        # it again and reports it failing, while still finishing.
        recent = (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        github.on(
            "GET",
            "/repos/octo/app/actions/runs",
            reply(200, {"workflow_runs": [run_item(3, created_at=recent)]}),
        )
        github.on("GET", "/repos/octo/app/actions/runs/3/jobs", reply(200, {"jobs": []}))
        assert await collector.run("runs")  # stores run 3; the window is still the old one
        assert not await collector.run("runs")
        async with app.state.services.sessionmaker() as db:
            from github_dashboard.models import SyncState

            state = await db.get(SyncState, "runs")
        assert "app: /repos/octo/app/actions/runs/2: 502 Bad" in state.last_error


class TestClient:
    async def test_a_304_keeps_paging_with_the_remembered_link(self, github: FakeGitHub) -> None:
        link = f'<{FakeGitHub.URL}/list?per_page=100&page=2>; rel="next"'
        first = iter([reply(200, [1], {"etag": '"a"', "link": link}), reply(304)])
        github.on(
            "GET",
            "/list",
            lambda r: reply(200, [2])(r) if r.url.params.get("page") == "2" else next(first)(r),
        )
        async with httpx2.AsyncClient(transport=github.transport) as http:
            client = GitHub(http, "t", api_url=FakeGitHub.URL)
            assert await client.paginate("/list") == [1, 2]
            assert await client.paginate("/list") == [1, 2]

    async def test_the_remembered_answers_are_bounded(self, github: FakeGitHub) -> None:
        github.on("GET", "/r", reply(200, {}, {"etag": '"x"'}))
        async with httpx2.AsyncClient(transport=github.transport) as http:
            client = GitHub(http, "t", api_url=FakeGitHub.URL)
            for n in range(CACHE_SIZE + 5):
                await client.get("/r", {"n": n})
            assert len(client._etags) == CACHE_SIZE

    async def test_a_network_failure_is_a_github_error(self) -> None:
        def fail(request):
            raise httpx2.ConnectTimeout("timed out")

        async with httpx2.AsyncClient(transport=httpx2.MockTransport(fail)) as http:
            client = GitHub(http, "t", api_url=FakeGitHub.URL)
            with pytest.raises(GitHubError) as raised:
                await client.get("/r")
        assert (raised.value.status, str(raised.value)) == (0, "/r: 0 timed out")

    async def test_a_moved_repository_is_followed(self, github: FakeGitHub) -> None:
        github.on("GET", "/old", reply(301, {}, {"location": f"{FakeGitHub.URL}/new"}))
        github.on("GET", "/new", reply(200, {"moved": True}))
        async with httpx2.AsyncClient(transport=github.transport) as http:
            assert await GitHub(http, "t", api_url=FakeGitHub.URL).get("/old") == {"moved": True}

    @pytest.mark.parametrize(
        ("header", "expected"),
        [
            ("2027-03-01 10:00:00 UTC", datetime(2027, 3, 1, 10, tzinfo=UTC)),
            ("2027-03-01 11:00:00 +0100", datetime(2027, 3, 1, 10, tzinfo=UTC)),
        ],
    )
    async def test_the_token_expiry_reads_either_form(
        self, github: FakeGitHub, header, expected
    ) -> None:
        github.on("GET", "/r", reply(200, {}, {"github-authentication-token-expiration": header}))
        async with httpx2.AsyncClient(transport=github.transport) as http:
            client = GitHub(http, "t", api_url=FakeGitHub.URL)
            await client.get("/r")
        assert client.token_expires_at == expected
