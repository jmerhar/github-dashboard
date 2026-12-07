"""The findings history, the notifications, and the Attention and PRs routes."""

from datetime import UTC, datetime, timedelta

import pytest
from fakes import FakeGitHub, pull_node, repo_node, repos_page
from jigkit.db import session_scope
from sqlalchemy import select

from github_dashboard import notifications
from github_dashboard.findings import record
from github_dashboard.models import Finding, Setting, SyncState
from github_dashboard.rules import Finding as Found

NOW = datetime(2026, 12, 7, 12, tzinfo=UTC)


def found(key: str = "k", severity: str = "warn", **fields) -> Found:
    values = {"key": key, "rule": "rule.test", "severity": severity, "title": f"title {key}"}
    values.update(fields)
    return Found(**values)


async def rows(app) -> list[Finding]:
    async with app.state.services.sessionmaker() as db:
        return list((await db.execute(select(Finding).order_by(Finding.id))).scalars())


async def recorded(app, items, now=NOW):
    async with session_scope(app.state.services.sessionmaker) as db:
        return await record(db, items, now)


class TestRecord:
    async def test_new_open_and_resolved_findings_are_told_apart(self, app) -> None:
        first = await recorded(app, [found("a"), found("b"), found("a")])
        assert [row.key for row in first.opened] == ["a", "b"]

        later = NOW + timedelta(minutes=5)
        second = await recorded(app, [found("a", title="changed")], later)
        assert (second.opened, second.escalated) == ([], [])
        assert [row.key for row in second.resolved] == ["b"]
        a, b = await rows(app)
        assert (a.title, a.first_seen_at, a.last_seen_at) == ("changed", NOW, later)
        assert b.resolved_at == later

    async def test_a_finding_that_returns_starts_a_new_row(self, app) -> None:
        await recorded(app, [found("a")])
        await recorded(app, [], NOW + timedelta(minutes=5))
        again = await recorded(app, [found("a")], NOW + timedelta(minutes=10))
        assert [row.key for row in again.opened] == ["a"]
        assert len(await rows(app)) == 2

    async def test_growing_more_severe_clears_the_acknowledgement(self, app) -> None:
        await recorded(app, [found("a", "info")])
        async with session_scope(app.state.services.sessionmaker) as db:
            row = (await db.execute(select(Finding))).scalar_one()
            row.acknowledged_at = row.notified_at = NOW
        more = await recorded(app, [found("a", "urgent")])
        assert [row.key for row in more.escalated] == ["a"]
        (row,) = await rows(app)
        assert (row.severity, row.acknowledged_at, row.notified_at) == ("urgent", None, None)
        less = await recorded(app, [found("a", "warn")])
        assert less.escalated == []

    async def test_history_older_than_a_year_is_dropped(self, app) -> None:
        await recorded(app, [found("old")], NOW - timedelta(days=400))
        await recorded(app, [], NOW - timedelta(days=399))
        await recorded(app, [found("new")])
        assert [row.key for row in await rows(app)] == ["new"]


class TestUrgent:
    async def test_new_urgent_findings_go_out_once(self, app, sender) -> None:
        await recorded(app, [found("u1", "urgent", repo="app", url="https://x.test/1"), found("w")])
        sessions = app.state.services.sessionmaker
        sent = await notifications.send_urgent(
            sessions, sender, "ntfy://t", NOW, "https://dash.test"
        )
        assert sent == 1
        assert sender.sent[0].title == "GitHub Dashboard: app: title u1"
        assert sender.sent[0].body == "- app: title u1\n  https://x.test/1\n\nhttps://dash.test"
        assert await notifications.send_urgent(sessions, sender, "ntfy://t", NOW, None) == 0
        assert len(sender.sent) == 1

    async def test_several_go_out_in_one_message_and_muted_ones_wait(self, app, sender) -> None:
        await recorded(app, [found("u1", "urgent"), found("u2", "urgent"), found("u3", "urgent")])
        async with session_scope(app.state.services.sessionmaker) as db:
            snoozed = (await db.execute(select(Finding).where(Finding.key == "u3"))).scalar_one()
            snoozed.snoozed_until = NOW + timedelta(days=1)
        sessions = app.state.services.sessionmaker
        assert await notifications.send_urgent(sessions, sender, "ntfy://t", NOW, None) == 2
        assert sender.sent[0].title == "GitHub Dashboard: 2 urgent findings"
        assert sender.sent[0].body == "- title u1\n- title u2"

    async def test_a_failed_send_is_tried_again(self, app, sender, caplog) -> None:
        await recorded(app, [found("u", "urgent")])
        sender.accept = False
        sessions = app.state.services.sessionmaker
        assert await notifications.send_urgent(sessions, sender, "ntfy://t", NOW, None) == 0
        assert "could not be sent" in caplog.text
        sender.accept = True
        assert await notifications.send_urgent(sessions, sender, "ntfy://t", NOW, None) == 1


class TestDigest:
    zone = UTC

    @pytest.mark.parametrize(
        ("clock", "last", "due"),
        [
            ("07:59", None, False),
            ("08:00", None, True),
            ("09:00", "2026-12-07T08:01:00+00:00", False),
            ("09:00", "2026-12-06T08:01:00+00:00", True),
        ],
    )
    def test_it_is_due_once_a_day_from_its_time(self, clock, last, due) -> None:
        now = datetime.fromisoformat(f"2026-12-07T{clock}:00+00:00")
        last_sent = datetime.fromisoformat(last) if last else None
        assert notifications.digest_due(now, "08:00", last_sent, self.zone) is due

    def test_an_unreadable_time_falls_back_to_eight(self, caplog) -> None:
        now = datetime.fromisoformat("2026-12-07T08:30:00+00:00")
        assert notifications.digest_due(now, "soon", None, self.zone) is True
        assert "unreadable digest time" in caplog.text

    async def test_it_lists_open_new_and_resolved(self, app, sender) -> None:
        await recorded(app, [found("gone")], NOW - timedelta(days=2))
        await recorded(app, [found("old", "warn"), found("gone")], NOW - timedelta(hours=30))
        await recorded(app, [found("old", "warn"), found("u", "urgent"), found("i", "info")])
        async with app.state.services.sessionmaker() as db:
            since = NOW - timedelta(days=1)
            title, body = await notifications.digest_message(db, NOW, since, False, None)
        assert title == "GitHub Dashboard: 1 urgent, 1 warnings, 1 for information"
        assert body.split("\n\n") == [
            "Urgent:\n- title u",
            "Warnings:\n- title old",
            "For information:\n- title i",
            "New since the last digest: 2",
            "Resolved:\n- title gone",
        ]

    async def test_a_quiet_day_sends_nothing_unless_always(self, app) -> None:
        async with app.state.services.sessionmaker() as db:
            assert await notifications.digest_message(db, NOW, None, False, None) is None
            title, body = await notifications.digest_message(db, NOW, None, True, "https://d.test")
        assert title == "GitHub Dashboard: all clear"
        assert body == "Nothing needs attention.\n\nhttps://d.test"


async def run(app, *jobs) -> list[bool]:
    return [await app.state.services.collector.run(job) for job in jobs]


class TestJobs:
    async def test_the_findings_job_records_and_sends_urgent_findings(
        self, app, github: FakeGitHub, sender
    ) -> None:
        red = repo_node("red")
        red["defaultBranchRef"]["target"]["statusCheckRollup"] = {"state": "FAILURE"}
        github.queue_graphql(repos_page([red]))

        assert await run(app, "repos", "findings") == [True, True]

        assert [row.key for row in await rows(app)] == ["ci_failing:red"]
        assert sender.titles == ["GitHub Dashboard: red: CI is failing on main"]

    async def test_switched_off_rules_and_notifications_stay_quiet(
        self, app, github: FakeGitHub, sender
    ) -> None:
        red = repo_node("red")
        red["defaultBranchRef"]["target"]["statusCheckRollup"] = {"state": "FAILURE"}
        github.queue_graphql(repos_page([red]), repos_page([red]))
        async with session_scope(app.state.services.sessionmaker) as db:
            db.add(Setting(key="notify.urgent", value={"enabled": False}))
        await run(app, "repos", "findings")
        assert sender.sent == []
        async with session_scope(app.state.services.sessionmaker) as db:
            db.add(Setting(key="rule.ci_failing", value={"enabled": False}))
        await run(app, "repos", "findings")
        assert (await rows(app))[0].resolved_at is not None

    async def test_the_digest_goes_out_once_a_day(self, app, sender, settings) -> None:
        collector = app.state.services.collector
        collector.now = lambda: datetime(2026, 12, 7, 9, tzinfo=UTC)
        async with session_scope(app.state.services.sessionmaker) as db:
            db.add(Setting(key="notify.digest", value={"params": {"always": True}}))

        assert await run(app, "digest", "digest") == [True, True]

        assert sender.titles == ["GitHub Dashboard: all clear"]
        collector.now = lambda: datetime(2026, 12, 8, 9, tzinfo=UTC)
        assert await run(app, "digest") == [True]
        assert len(sender.sent) == 2
        async with app.state.services.sessionmaker() as db:
            sent = await db.get(SyncState, "digest_sent")
        assert sent.last_success_at == datetime(2026, 12, 8, 9, tzinfo=UTC)

    async def test_the_digest_waits_for_its_time_and_retries_a_failure(self, app, sender) -> None:
        collector = app.state.services.collector
        collector.now = lambda: datetime(2026, 12, 7, 7, tzinfo=UTC)
        async with session_scope(app.state.services.sessionmaker) as db:
            db.add(Setting(key="notify.digest", value={"params": {"always": True}}))
        assert await run(app, "digest") == [True]
        assert sender.sent == []

        collector.now = lambda: datetime(2026, 12, 7, 9, tzinfo=UTC)
        sender.accept = False
        assert await run(app, "digest") == [False]
        sender.accept = True
        assert await run(app, "digest") == [True]
        assert len(sender.sent) == 2

    async def test_without_a_notify_url_or_with_the_digest_off_nothing_is_sent(
        self, app, sender, settings
    ) -> None:
        app.state.services.collector.now = lambda: datetime(2026, 12, 7, 9, tzinfo=UTC)
        async with session_scope(app.state.services.sessionmaker) as db:
            db.add(Setting(key="notify.digest", value={"enabled": False}))
        assert await run(app, "digest") == [True]
        settings.notify_url = None
        assert await run(app, "digest", "findings") == [True, True]
        assert sender.sent == []


class TestAttention:
    async def test_findings_are_listed_open_muted_and_resolved(self, client, user, app) -> None:
        from github_dashboard.models import utcnow

        now = utcnow()
        await recorded(app, [found("w", "warn"), found("u", "urgent"), found("m"), found("r")], now)
        await recorded(app, [found("w", "warn"), found("u", "urgent"), found("m")], now)
        listed = (await client.get("/api/findings")).json()
        ids = {item["title"]: item["id"] for item in listed["open"]}
        assert [item["title"] for item in listed["open"]] == ["title u", "title m", "title w"]
        assert [item["title"] for item in listed["resolved"]] == ["title r"]

        snoozed = await client.post(f"/api/findings/{ids['title m']}/snooze", json={"days": 7})
        assert snoozed.json()["snoozed_until"] is not None
        acked = await client.post(f"/api/findings/{ids['title w']}/acknowledge")
        assert acked.json()["acknowledged_at"] is not None
        listed = (await client.get("/api/findings")).json()
        assert [item["title"] for item in listed["open"]] == ["title u"]
        assert [item["title"] for item in listed["muted"]] == ["title m", "title w"]

        restored = await client.post(f"/api/findings/{ids['title w']}/restore")
        assert (restored.json()["acknowledged_at"], restored.json()["snoozed_until"]) == (
            None,
            None,
        )

    async def test_a_resolved_or_unknown_finding_cannot_be_snoozed(self, client, user, app) -> None:
        await recorded(app, [found("r")])
        await recorded(app, [])
        (row,) = await rows(app)
        assert (await client.post(f"/api/findings/{row.id}/acknowledge")).status_code == 404
        assert (await client.post("/api/findings/999/restore")).status_code == 404
        bad = await client.post(f"/api/findings/{row.id}/snooze", json={"days": 0})
        assert bad.status_code == 422


class TestPulls:
    async def test_pull_requests_are_grouped_by_who_they_wait_on(
        self, client, user, app, github: FakeGitHub
    ) -> None:
        prs = [
            pull_node(1),
            pull_node(2, author="octo", createdAt="2026-10-01T00:00:00Z"),
            pull_node(3, author="stranger"),
            pull_node(4, author="renovate"),
        ]
        prs[3]["author"]["__typename"] = "Bot"
        archived = repo_node("old", isArchived=True, pullRequests={"nodes": [pull_node(9)]})
        github.queue_graphql(repos_page([repo_node("app", pullRequests={"nodes": prs}), archived]))
        await app.state.services.collector.run("repos")

        listed = (await client.get("/api/pulls")).json()

        assert [(p["number"], p["group"], p["verdict"]) for p in listed] == [
            (2, "mine", None),
            (1, "dependabot", "pending"),
            (3, "review", None),
            (4, "bot", None),
        ]

    async def test_the_pages_follow_their_switches(self, client, user) -> None:
        for page, path in (("page.pulls", "/api/pulls"), ("page.attention", "/api/findings")):
            await client.put(f"/api/features/{page}", json={"enabled": False})
            assert (await client.get(path)).status_code == 404


async def test_findings_pulls_and_workflows_say_when_theirs_is_a_fork(
    client, user, app, github: FakeGitHub
) -> None:
    from fakes import reply, run_item

    upstream = repo_node("upstream", isFork=True, pullRequests={"nodes": [pull_node(1)]})
    github.queue_graphql(repos_page([upstream, repo_node("own")]))
    for name in ("upstream", "own"):
        github.on("GET", f"/repos/octo/{name}/actions/runs", reply(200, {"workflow_runs": []}))
    github.on(
        "GET", "/repos/octo/upstream/actions/runs", reply(200, {"workflow_runs": [run_item(5)]})
    )
    github.on("GET", "/repos/octo/upstream/actions/runs/5/jobs", reply(200, {"jobs": []}))
    collector = app.state.services.collector
    assert await collector.run("repos") and await collector.run("runs")
    await recorded(app, [found("a", repo="upstream"), found("b", repo="own"), found("c")])

    listed = {f["title"]: f["fork"] for f in (await client.get("/api/findings")).json()["open"]}
    assert listed == {"title a": True, "title b": False, "title c": False}
    assert [p["fork"] for p in (await client.get("/api/pulls")).json()] == [True]
    assert [w["fork"] for w in (await client.get("/api/ci")).json()["workflows"]] == [True]


class TestPullActions:
    @pytest.mark.parametrize(
        ("group", "state", "draft", "outcome", "fork", "expected"),
        [
            ("dependabot", "SUCCESS", False, "merge", False, ("automatic", "auto_merge")),
            ("dependabot", "PENDING", False, "pending", False, ("waiting", "checks_running")),
            ("dependabot", "FAILURE", False, "failing", False, ("attention", "fix_checks")),
            ("dependabot", "FAILURE", False, "majors", False, ("attention", "migrate")),
            ("dependabot", "SUCCESS", False, "held", False, ("waiting", "held")),
            ("dependabot", None, False, "no_checks", False, ("attention", "no_checks")),
            ("dependabot", None, False, "no_checks", True, ("waiting", "fork")),
            ("review", "SUCCESS", False, None, False, ("attention", "review")),
            ("review", "FAILURE", False, None, False, ("attention", "review")),
            ("review", "SUCCESS", True, None, False, ("waiting", "draft")),
            ("mine", "SUCCESS", False, None, False, ("attention", "ready")),
            ("mine", "FAILURE", False, None, False, ("attention", "fix_checks")),
            ("mine", "EXPECTED", False, None, False, ("waiting", "checks_running")),
            ("bot", "SUCCESS", False, None, False, ("attention", "review")),
            ("bot", "ERROR", False, None, False, ("attention", "fix_checks")),
        ],
    )
    def test_each_pull_request_waits_on_the_right_thing(
        self, group, state, draft, outcome, fork, expected
    ) -> None:
        from github_dashboard.api.routers.pulls import action

        assert action(group, state, draft, outcome, fork) == expected

    async def test_those_waiting_on_the_owner_come_first(self, client, user, app, github) -> None:
        green = pull_node(1, createdAt="2026-10-01T00:00:00Z")
        green["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["state"] = "SUCCESS"
        failing = pull_node(2, createdAt="2026-11-01T00:00:00Z")
        failing["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["state"] = "FAILURE"
        stranger = pull_node(3, author="stranger", createdAt="2026-11-15T00:00:00Z")
        stranger["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["state"] = "SUCCESS"
        github.queue_graphql(
            repos_page([repo_node("app", pullRequests={"nodes": [green, failing, stranger]})])
        )
        await app.state.services.collector.run("repos")

        listed = (await client.get("/api/pulls")).json()

        assert [(p["number"], p["action"], p["reason"]) for p in listed] == [
            (2, "attention", "fix_checks"),
            (3, "attention", "review"),
            (1, "automatic", "auto_merge"),
        ]
