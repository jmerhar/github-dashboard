"""The collector: running jobs, recording how they went, the switches, the heartbeat."""

import asyncio
import logging
from datetime import UTC

import pytest
from fakes import FakeGitHub, reply, repo_node, repos_page
from jigkit.db import session_scope

from github_dashboard import features
from github_dashboard.api.app import create_app
from github_dashboard.collect import Collector
from github_dashboard.models import Setting, SyncState


async def state(app, job: str) -> SyncState | None:
    async with app.state.services.sessionmaker() as db:
        return await db.get(SyncState, job)


async def test_a_success_is_recorded_and_clears_the_failures(app, github: FakeGitHub) -> None:
    collector = app.state.services.collector
    github.queue_graphql({"repositoryOwner": None}, repos_page([repo_node("a")]))

    assert not await collector.run("repos")
    failed = await state(app, "repos")
    assert (failed.failures, failed.last_success_at) == (1, None)
    assert failed.failing_since == failed.last_error_at
    github.graphql.insert(0, reply(200, {"data": {"repositoryOwner": None}}))
    assert not await collector.run("repos")
    again = await state(app, "repos")
    assert (again.failures, again.failing_since) == (2, failed.failing_since)
    assert "no GitHub account or organisation named 'octo'" in failed.last_error

    assert await collector.run("repos")
    recovered = await state(app, "repos")
    assert (recovered.failures, recovered.failing_since) == (0, None)
    assert recovered.last_success_at is not None
    assert recovered.last_error_at == again.last_error_at


async def test_an_error_without_a_message_is_named_by_its_type(app, monkeypatch) -> None:
    collector = app.state.services.collector

    async def broken() -> None:
        raise TimeoutError

    monkeypatch.setitem(collector.jobs, "repos", broken)

    assert not await collector.run("repos")
    assert (await state(app, "repos")).last_error == "TimeoutError"


async def test_a_job_no_enabled_feature_needs_is_skipped(app, github: FakeGitHub) -> None:
    async with session_scope(app.state.services.sessionmaker) as db:
        for feature in features.FEATURES:
            if "repos" in feature.jobs:
                db.add(Setting(key=feature.key, value={"enabled": False}))

    assert await app.state.services.collector.run("repos")
    assert github.requests == []
    assert await state(app, "repos") is None


async def test_without_a_token_only_the_snapshot_runs(settings, sender) -> None:
    settings.github_token = None
    application = create_app(settings, sender)
    async with application.router.lifespan_context(application):
        collector = application.state.services.collector
        assert list(collector.jobs) == ["findings", "digest", "snapshot"]
        assert collector.github is None


async def test_a_fully_successful_round_beats_the_heartbeat(settings, sender, github) -> None:
    settings.heartbeat_url = "https://kuma.test/api/push/token"
    github.on("GET", "/api/push/token", reply(200, {"ok": True}))
    github.on("GET", "/repos/octo/a/actions/workflows", reply(200, {"workflows": []}))
    github.on("GET", "/repos/octo/a/actions/runs", reply(200, {"workflow_runs": []}))
    github.on("GET", "/users/octo/settings/billing/usage", reply(200, {"usageItems": []}))
    github.queue_graphql(repos_page([repo_node("a")]), {"repositoryOwner": None})
    application = create_app(settings, sender, github.transport)
    async with application.router.lifespan_context(application):
        services = application.state.services
        async with services.engine.begin() as connection:
            from github_dashboard.models import Base

            await connection.run_sync(Base.metadata.create_all)
        schedule = services.collector.schedule
        await schedule.round()
        await asyncio.sleep(0)  # the heartbeat's own task makes the call
        await asyncio.sleep(0)
        beats = [r for r in github.requests if r.url.host == "kuma.test"]
        assert len(beats) == 1

        services.collector.refresh()
        await schedule.round()  # the repos job fails this time
        await asyncio.sleep(0)
        assert len([r for r in github.requests if r.url.host == "kuma.test"]) == 1


async def test_start_and_stop_follow_the_configuration(settings, sender, caplog) -> None:
    caplog.set_level(logging.INFO)
    application = create_app(settings, sender)
    async with application.router.lifespan_context(application):
        assert "collector disabled by configuration" in caplog.text
        await application.state.services.collector.stop()  # never started: nothing to stop


@pytest.mark.parametrize("configured", [True, False])
async def test_an_enabled_collector_runs_until_stopped(settings, configured, caplog) -> None:
    settings.scheduler_enabled = True
    github = object() if configured else None
    # Stopped before its first round can run, so nothing is fetched.
    collector = Collector(settings, None, None, github)  # type: ignore[arg-type]
    collector.start()
    assert collector._task is not None
    await collector.stop()
    assert collector._task is None
    assert ("nothing will be collected" in caplog.text) is not configured


def test_the_reporter_stays_quiet_on_a_problem() -> None:
    from github_dashboard.collect import _Reporter

    reporter = _Reporter(Collector(None, None, None, None))  # type: ignore[arg-type]
    reporter.problem("handled elsewhere")
    reporter.succeeded()  # no heartbeat configured: nothing to call
    assert reporter.clock() > 0


async def test_the_reporter_sleeps() -> None:
    from github_dashboard.collect import _Reporter

    await _Reporter(Collector(None, None, None, None)).sleep(0)  # type: ignore[arg-type]


def test_the_clock_is_aware() -> None:
    assert Collector(None, None, None, None).now().tzinfo is UTC  # type: ignore[arg-type]
