"""GitHub's webhook: the side listener, signatures, what each event asks for, and the collector's
targeted refresh, slowed polling and published changes."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fakes import FakeGitHub, reply, repo_node, repos_page, run_item
from jigkit.db import session_scope
from pydantic import ValidationError
from sqlalchemy import select

from github_dashboard import webhook
from github_dashboard.api.app import create_app
from github_dashboard.api.routers import events as events_route
from github_dashboard.collect import REPOS_GAP, SAFETY_NET
from github_dashboard.config import Settings
from github_dashboard.events import Broadcaster, next_changes
from github_dashboard.models import Setting, WebhookDelivery, utcnow
from github_dashboard.rules import Context
from github_dashboard.rules.collector import health
from github_dashboard.webhook import Refresh, plan, verify

SECRET = "webhook-secret"


@pytest.fixture
def settings(settings: Settings) -> Settings:
    """The shared settings, with the webhook listening on a port the system picks."""
    settings.github_webhook_secret = SECRET
    settings.webhook_port = 0
    return settings


def sign(body: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def delivery_headers(body: bytes, event: str, delivery: str = "d-1", **extra: str) -> dict:
    return {
        "X-GitHub-Event": event,
        "X-GitHub-Delivery": delivery,
        "X-Hub-Signature-256": sign(body),
        "Content-Type": "application/json",
        **extra,
    }


def payload(name: str = "a", owner: str = "octo", **extra: Any) -> bytes:
    repository = {"full_name": f"{owner}/{name}", "default_branch": "main"}
    return json.dumps({"repository": repository, **extra}).encode()


@pytest.fixture
async def hooks(app) -> AsyncIterator[httpx.AsyncClient]:
    """A client of the webhook's own listener, over the network as GitHub reaches it."""
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{app.state.side.port}") as client:
        yield client


async def deliveries(app) -> list[WebhookDelivery]:
    async with app.state.services.sessionmaker() as db:
        return list(
            (await db.execute(select(WebhookDelivery).order_by(WebhookDelivery.id))).scalars()
        )


# --- signatures and what each event asks for --------------------------------------------------


def test_only_the_body_s_hmac_under_the_secret_verifies() -> None:
    body = b'{"zen": "hi"}'
    assert verify(SECRET, body, sign(body))
    assert not verify(SECRET, body, sign(body, "other"))
    assert not verify(SECRET, body + b" ", sign(body))
    assert not verify(SECRET, body, sign(body).removeprefix("sha256="))
    assert not verify(SECRET, body, None)
    assert not verify(SECRET, body, "")


@pytest.mark.parametrize(
    "event", ["pull_request", "pull_request_review", "status", "check_suite", "issues", "release"]
)
def test_pull_request_and_check_events_read_the_repositories(event: str) -> None:
    assert plan(event, json.loads(payload()), "octo") == (Refresh(repos=True), "a")


def test_a_workflow_run_reads_that_repository_s_runs() -> None:
    assert plan("workflow_run", json.loads(payload()), "OCTO") == (
        Refresh(repos=True, runs={"a"}),
        "a",
    )


def test_a_repository_event_reads_its_workflows() -> None:
    assert plan("repository", json.loads(payload()), "octo") == (
        Refresh(repos=True, workflows={"a"}),
        "a",
    )


def push(ref: str = "refs/heads/main", **files: list[str]) -> dict:
    return json.loads(payload(ref=ref, commits=[{"added": [], **files}, {}]))


def test_a_push_reads_workflows_only_when_it_changes_one_on_the_default_branch() -> None:
    assert plan("push", push(modified=["README.md"]), "octo") == (Refresh(repos=True), "a")
    for key in ("added", "modified", "removed"):
        changed = push(**{key: [".github/workflows/ci.yml"]})
        assert plan("push", changed, "octo")[0] == Refresh(repos=True, workflows={"a"})
    elsewhere = push("refs/heads/topic", modified=[".github/workflows/ci.yml"])
    assert plan("push", elsewhere, "octo")[0] == Refresh(repos=True)


def test_installing_the_app_on_repositories_reads_the_owner_s_among_them() -> None:
    body = {
        "repositories_added": [
            {"full_name": "octo/a"},
            {"full_name": "someone/b"},
            {"full_name": "nonsense"},
        ]
    }
    assert plan("installation_repositories", body, "octo") == (
        Refresh(repos=True, workflows={"a"}),
        None,
    )
    assert plan("installation", {}, "octo") == (Refresh(repos=True), None)


def test_an_event_with_nothing_to_read_asks_for_nothing() -> None:
    assert plan("ping", {"zen": "hi"}, "octo") == (Refresh(), None)
    assert plan("star", json.loads(payload()), "octo") == (Refresh(), "a")
    assert plan("push", json.loads(payload(owner="someone")), "octo") == (Refresh(), None)
    assert plan("push", {"repository": {"full_name": 7}}, "octo") == (Refresh(), None)


def test_refreshes_merge() -> None:
    merged = Refresh(runs={"a"})
    merged.merge(Refresh(repos=True, workflows={"b"}, runs={"c"}))
    assert merged == Refresh(repos=True, workflows={"b"}, runs={"a", "c"})
    assert not Refresh()
    assert Refresh(workflows={"a"})


# --- the side listener ------------------------------------------------------------------------


async def test_a_signed_delivery_is_taken_and_queued(app, hooks) -> None:
    body = payload()
    response = await hooks.post(
        "/hooks/github", content=body, headers=delivery_headers(body, "workflow_run")
    )

    assert (response.status_code, response.text) == (202, "accepted")
    assert app.state.services.collector.pending == Refresh(repos=True, runs={"a"})
    [row] = await deliveries(app)
    assert (row.delivery, row.event, row.repo, row.outcome) == (
        "d-1",
        "workflow_run",
        "a",
        "accepted",
    )


async def test_a_signed_delivery_with_nothing_to_read_is_kept_as_ignored(app, hooks) -> None:
    body = b'{"zen": "hi"}'
    response = await hooks.post(
        "/hooks/github", content=body, headers=delivery_headers(body, "ping")
    )

    assert (response.status_code, response.text) == (202, "ignored")
    assert not app.state.services.collector.pending
    assert [row.outcome for row in await deliveries(app)] == ["ignored"]


async def test_an_unsigned_or_wrongly_signed_delivery_is_refused_and_counted(app, hooks) -> None:
    body = payload()
    headers = delivery_headers(body, "push")
    wrong = {**headers, "X-Hub-Signature-256": sign(body, "guess")}
    unsigned = {key: value for key, value in headers.items() if key != "X-Hub-Signature-256"}

    for sent in (wrong, unsigned):
        response = await hooks.post("/hooks/github", content=body, headers=sent)
        assert response.status_code == 401
    assert not app.state.services.collector.pending
    assert [row.outcome for row in await deliveries(app)] == ["bad_signature"] * 2


async def test_a_redelivery_is_not_queued_twice_and_a_forgery_cannot_claim_its_id(
    app, hooks
) -> None:
    body = payload()
    forged = {**delivery_headers(body, "push"), "X-Hub-Signature-256": sign(body, "guess")}
    assert (await hooks.post("/hooks/github", content=body, headers=forged)).status_code == 401

    first = await hooks.post("/hooks/github", content=body, headers=delivery_headers(body, "push"))
    app.state.services.collector.pending = Refresh()
    again = await hooks.post("/hooks/github", content=body, headers=delivery_headers(body, "push"))

    assert (first.status_code, again.status_code, again.text) == (202, 200, "duplicate")
    assert not app.state.services.collector.pending
    assert [row.outcome for row in await deliveries(app)] == ["bad_signature", "accepted"]


async def test_deliveries_without_an_id_are_all_taken(app, hooks) -> None:
    body = payload()
    for _ in range(2):
        response = await hooks.post(
            "/hooks/github", content=body, headers=delivery_headers(body, "push", delivery="")
        )
        assert response.status_code == 202
    assert len(await deliveries(app)) == 2


async def test_a_body_that_is_too_large_or_of_unknown_length_is_refused(
    app, hooks, monkeypatch
) -> None:
    monkeypatch.setattr(webhook, "MAX_BODY", 10)
    body = payload()
    response = await hooks.post(
        "/hooks/github", content=body, headers=delivery_headers(body, "push")
    )
    assert response.status_code == 413

    async def chunks() -> AsyncIterator[bytes]:
        yield body

    streamed = await hooks.post(
        "/hooks/github", content=chunks(), headers=delivery_headers(body, "push")
    )
    assert streamed.status_code == 411
    assert await deliveries(app) == []


async def test_a_signed_body_that_is_not_json_is_refused(app, hooks) -> None:
    body = b"not json"
    response = await hooks.post(
        "/hooks/github", content=body, headers=delivery_headers(body, "push")
    )
    assert response.status_code == 400
    assert await deliveries(app) == []


async def test_a_signed_body_that_is_not_an_object_asks_for_nothing(app, hooks) -> None:
    body = b"[1, 2]"
    response = await hooks.post(
        "/hooks/github", content=body, headers=delivery_headers(body, "push")
    )
    assert (response.status_code, response.text) == (202, "ignored")


async def test_a_sender_over_its_budget_is_refused(app, monkeypatch) -> None:
    monkeypatch.setattr(webhook, "BURST", 2)
    monkeypatch.setattr(webhook, "RATE", 0.001)
    side = webhook.create_side_app(app.state.services)
    body = b'{"zen": "hi"}'
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=side), base_url="http://hooks.test"
    ) as client:
        codes = [
            (
                await client.post(
                    "/hooks/github",
                    content=body,
                    headers=delivery_headers(body, "ping", delivery=str(n)),
                )
            ).status_code
            for n in range(3)
        ]
        assert codes == [202, 202, 429]
    # A request with no client address shares one budget, as "unknown".
    anonymous = httpx.ASGITransport(app=side, client=None)  # type: ignore[arg-type]
    async with httpx.AsyncClient(transport=anonymous, base_url="http://hooks.test") as client:
        response = await client.post(
            "/hooks/github", content=body, headers=delivery_headers(body, "ping", delivery="x")
        )
        assert response.status_code == 202


async def test_only_the_newest_deliveries_are_kept(app, hooks, monkeypatch) -> None:
    monkeypatch.setattr(webhook, "KEPT", 3)
    body = b'{"zen": "hi"}'
    for n in range(5):
        await hooks.post(
            "/hooks/github", content=body, headers=delivery_headers(body, "ping", delivery=f"d{n}")
        )
    assert [row.delivery for row in await deliveries(app)] == ["d2", "d3", "d4"]


async def test_the_side_listener_serves_the_webhook_and_nothing_else(app, hooks, client) -> None:
    for path in (
        "/",
        "/api/health",
        "/api/auth/me",
        "/api/status",
        "/api/docs",
        "/api/openapi.json",
    ):
        assert (await hooks.get(path)).status_code == 404, path
    assert (await hooks.get("/hooks/github")).status_code == 405
    assert (await client.post("/hooks/github", content=b"{}")).status_code in (404, 405)
    assert (await client.get("/api/health")).status_code == 200


async def test_without_a_webhook_port_there_is_no_side_listener(settings, sender) -> None:
    settings.webhook_port = None
    application = create_app(settings, sender)
    async with application.router.lifespan_context(application):
        assert application.state.side is None
        assert "webhook" not in application.state.services.collector.jobs


async def test_the_side_listener_stops_with_the_application(settings, sender) -> None:
    application = create_app(settings, sender)
    async with application.router.lifespan_context(application):
        port = application.state.side.port
    with pytest.raises(httpx.ConnectError):
        async with httpx.AsyncClient() as client:
            await client.post(f"http://127.0.0.1:{port}/hooks/github")


def test_a_webhook_port_without_a_secret_is_refused(data_dir) -> None:
    with pytest.raises(ValidationError, match="WEBHOOK_PORT needs GITHUB_WEBHOOK_SECRET"):
        Settings(data_dir=data_dir, webhook_port=8001)
    assert (
        Settings(data_dir=data_dir, webhook_port=8001, github_webhook_secret="s").webhook_port
        == 8001
    )


# --- the collector's side ---------------------------------------------------------------------


async def stored_repos(app, github: FakeGitHub, *names: str) -> None:
    github.queue_graphql(repos_page([repo_node(name) for name in names]))
    assert await app.state.services.collector.run("repos")


async def test_the_webhook_job_does_nothing_without_pending_work(app, github) -> None:
    collector = app.state.services.collector
    assert await collector._tick()
    assert github.requests == []


async def test_the_webhook_job_reads_only_the_repositories_named(app, github) -> None:
    await stored_repos(app, github, "a", "b")
    github.requests.clear()
    github.on("GET", "/repos/octo/a/actions/runs", reply(200, {"workflow_runs": [run_item(1)]}))
    github.on("GET", "/repos/octo/a/actions/runs/1/jobs", reply(200, {"jobs": []}))
    github.on("GET", "/repos/octo/b/actions/workflows", reply(200, {"workflows": []}))
    collector = app.state.services.collector
    collector.queue(Refresh(runs={"a"}))
    collector.queue(Refresh(workflows={"b"}))

    assert await collector._tick()

    paths = sorted({request.url.path for request in github.requests})
    assert paths == [
        "/repos/octo/a/actions/runs",
        "/repos/octo/a/actions/runs/1/jobs",
        "/repos/octo/b/actions/workflows",
    ]
    assert not collector.pending
    async with app.state.services.sessionmaker() as db:
        from github_dashboard.models import SyncState

        assert (await db.get(SyncState, "webhook")).last_success_at is not None
        assert (await db.get(SyncState, "findings")).last_success_at is not None


async def repo_names(app) -> list[str]:
    from github_dashboard.models import Repo

    async with app.state.services.sessionmaker() as db:
        return sorted((await db.execute(select(Repo.name))).scalars())


async def test_the_webhook_job_reads_the_repositories_when_asked(app, github) -> None:
    github.queue_graphql(repos_page([repo_node("a"), repo_node("new")]))
    collector = app.state.services.collector
    collector.queue(Refresh(repos=True))

    assert await collector._tick()
    assert await repo_names(app) == ["a", "new"]


async def test_reading_every_repository_waits_a_minute_after_the_last_read(app, github) -> None:
    await stored_repos(app, github, "a")
    github.requests.clear()
    github.on("GET", "/repos/octo/a/actions/runs", reply(200, {"workflow_runs": []}))
    collector = app.state.services.collector
    collector.queue(Refresh(repos=True, runs={"a"}))

    assert await collector._tick()
    assert [r.url.path for r in github.requests] == ["/repos/octo/a/actions/runs"]
    assert collector.pending == Refresh(repos=True)
    assert await collector._tick()  # still too soon: nothing runs
    assert len(github.requests) == 1

    read_at = collector._repos_read_at
    github.queue_graphql(repos_page([repo_node("a"), repo_node("new")]))
    collector.now = lambda: read_at + REPOS_GAP
    assert await collector._tick()
    assert not collector.pending
    assert await repo_names(app) == ["a", "new"]


async def test_a_failed_webhook_round_is_left_to_the_polls(app, github) -> None:
    await stored_repos(app, github, "a")
    github.on("GET", "/repos/octo/a/actions/runs", reply(500, {"message": "down"}))
    collector = app.state.services.collector
    collector.queue(Refresh(runs={"a"}))

    assert not await collector._tick()
    assert not collector.pending
    async with app.state.services.sessionmaker() as db:
        from github_dashboard.models import SyncState

        assert (await db.get(SyncState, "webhook")).failures == 1
        assert await db.get(SyncState, "findings") is None


async def test_the_webhook_job_skips_what_no_enabled_feature_needs(app, github) -> None:
    from github_dashboard import features

    async with session_scope(app.state.services.sessionmaker) as db:
        for feature in features.FEATURES:
            if feature.jobs:
                db.add(Setting(key=feature.key, value={"enabled": False}))
    collector = app.state.services.collector
    collector.queue(Refresh(repos=True, workflows={"a"}, runs={"a"}))

    assert await collector._tick()
    assert github.requests == []


async def add_delivery(app, *, ago: timedelta, outcome: str = "accepted") -> None:
    async with session_scope(app.state.services.sessionmaker) as db:
        db.add(
            WebhookDelivery(delivery="d", event="push", outcome=outcome, received_at=utcnow() - ago)
        )


async def test_polling_slows_while_deliveries_arrive(app, github) -> None:
    collector = app.state.services.collector
    schedule = collector.schedule
    clock = schedule._reporter.clock

    await stored_repos(app, github, "a")
    assert schedule._due["repos"] < clock() + 1  # not moved: no deliveries yet
    assert (await collector.intervals())["repos"] == 600

    await add_delivery(app, ago=timedelta(hours=1))
    await stored_repos(app, github, "a")
    assert schedule._due["repos"] == pytest.approx(clock() + SAFETY_NET, abs=5)
    intervals = await collector.intervals()
    assert (intervals["repos"], intervals["runs"], intervals["workflows"]) == (
        SAFETY_NET,
        SAFETY_NET,
        3600,
    )
    assert intervals["findings"] == 300


@pytest.mark.parametrize(
    ("ago", "outcome"), [(timedelta(hours=25), "accepted"), (timedelta(hours=1), "bad_signature")]
)
async def test_old_or_refused_deliveries_do_not_slow_polling(app, ago, outcome) -> None:
    await add_delivery(app, ago=ago, outcome=outcome)
    assert not await app.state.services.collector.webhooks_live()


async def test_without_a_webhook_polling_never_slows(settings, sender) -> None:
    settings.webhook_port = None
    application = create_app(settings, sender)
    async with application.router.lifespan_context(application):
        assert not await application.state.services.collector.webhooks_live()


async def test_a_job_that_stored_something_is_published(app, github) -> None:
    collector = app.state.services.collector
    with collector.events.subscribe() as queue:
        assert await collector.run("findings")
        assert await collector.run("digest")
        assert await next_changes(queue, 0.1) == ["findings"]


# --- the rule ---------------------------------------------------------------------------------


def context(**webhook_facts: Any) -> Context:
    return Context(
        now=utcnow(),
        owner="octo",
        repos=[],
        jobs={},
        needed_jobs=set(),
        rate={},
        token_expires_at=None,
        **webhook_facts,
    )


PARAMS = {"stale_minutes": 60, "token_days": 14, "webhook_hours": 24}


def test_a_silent_webhook_is_urgent() -> None:
    now = utcnow()
    assert health(context(webhook_since=now - timedelta(hours=1)), PARAMS) == []
    [silent] = health(context(webhook_since=now - timedelta(hours=25)), PARAMS)
    assert (silent.key, silent.severity) == ("collector:webhook", "urgent")
    recent = context(webhook_since=now - timedelta(days=9), webhook_last=now - timedelta(hours=2))
    assert health(recent, PARAMS) == []
    stale = context(webhook_since=now - timedelta(hours=1), webhook_last=now - timedelta(hours=30))
    assert [f.key for f in health(stale, PARAMS)] == ["collector:webhook"]
    assert health(context(webhook_last=now - timedelta(days=9)), PARAMS) == []


async def test_the_rule_sees_the_last_delivery(app) -> None:
    from github_dashboard import findings

    await add_delivery(app, ago=timedelta(hours=3))
    async with app.state.services.sessionmaker() as db:
        ctx = await findings.context(db, utcnow(), "octo", None, webhook_since=utcnow())
        assert ctx.webhook_last is not None
        assert (await findings.context(db, utcnow(), "octo", None)).webhook_last is None


# --- the status API ---------------------------------------------------------------------------


async def test_the_status_reports_the_deliveries(app, client, user) -> None:
    await add_delivery(app, ago=timedelta(hours=30))
    for event, outcome in [
        ("push", "accepted"),
        ("push", "accepted"),
        ("ping", "ignored"),
        ("x", "bad_signature"),
    ]:
        async with session_scope(app.state.services.sessionmaker) as db:
            db.add(WebhookDelivery(delivery="d", event=event, outcome=outcome))

    body = (await client.get("/api/status")).json()

    hook = body["webhook"]
    assert (hook["configured"], hook["live"], hook["refused"]) == (True, True, 1)
    assert (hook["last_event"], hook["last_outcome"]) == ("x", "bad_signature")
    assert hook["events"] == [{"event": "push", "count": 2}, {"event": "ping", "count": 1}]
    every = {job["name"]: job["every"] for job in body["jobs"]}
    assert (every["webhook"], every["repos"]) == (5, SAFETY_NET)


async def test_the_status_without_deliveries(client, user) -> None:
    hook = (await client.get("/api/status")).json()["webhook"]
    assert hook == {
        "configured": True,
        "live": False,
        "last_at": None,
        "last_event": None,
        "last_outcome": None,
        "events": [],
        "refused": 0,
    }


# --- the event stream -------------------------------------------------------------------------


async def test_a_broadcaster_hands_each_name_to_every_subscriber_with_room() -> None:
    events = Broadcaster(depth=2)
    with events.subscribe() as first, events.subscribe() as second:
        assert events.subscribers == 2
        for name in ("repos", "runs", "repos"):
            events.publish(name)
        assert (first.qsize(), second.qsize()) == (2, 2)
        assert await next_changes(first, 0.1) == ["repos", "runs"]
    assert events.subscribers == 0
    events.publish("repos")  # nobody listening: nothing to do


async def test_waiting_for_changes_times_out_empty() -> None:
    assert await next_changes(asyncio.Queue(), 0.01) == []


async def test_the_stream_announces_changes_and_keeps_an_idle_connection_open(monkeypatch) -> None:
    monkeypatch.setattr(events_route, "KEEPALIVE", 0.01)
    events = Broadcaster()
    lines = events_route.stream(events)

    assert await anext(lines) == "retry: 5000\n\n"
    assert await anext(lines) == ": idle\n\n"
    assert events.subscribers == 1
    events.publish("runs")
    events.publish("repos")
    assert json.loads((await anext(lines)).removeprefix("data: ")) == {"changed": ["repos", "runs"]}
    await lines.aclose()
    assert events.subscribers == 0


async def test_the_event_stream_needs_a_login_and_is_not_buffered(app, client) -> None:
    assert (await client.get("/api/events")).status_code == 401
    response = await events_route.events(app.state.services)
    assert response.media_type == "text/event-stream"
    assert (response.headers["cache-control"], response.headers["x-accel-buffering"]) == (
        "no-cache",
        "no",
    )
    await response.body_iterator.aclose()  # type: ignore[attr-defined]
