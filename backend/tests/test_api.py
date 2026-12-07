"""The dashboard's own routes: repositories, feature switches and the collector's status."""

from datetime import UTC, datetime

import pytest
from fakes import FakeGitHub, pull_node, reply, repo_node, repos_page

from github_dashboard import features
from github_dashboard.features import Feature


async def sync(app, github: FakeGitHub, *nodes) -> None:
    github.queue_graphql(repos_page(list(nodes)))
    assert await app.state.services.collector.run("repos")


async def test_repositories_are_listed_with_their_pulls_counted(
    client, user, app, github: FakeGitHub
) -> None:
    prs = [pull_node(1), pull_node(2, author="octo"), pull_node(3, author="stranger")]
    await sync(app, github, repo_node("b"), repo_node("a", pullRequests={"nodes": prs}))

    rows = (await client.get("/api/repos")).json()

    assert [row["name"] for row in rows] == ["a", "b"]
    assert rows[0]["pulls"] == {"dependabot": 1, "mine": 1, "others": 1}
    assert rows[0]["alerts_pause_at"].startswith("2027-11-20T12:00:00")


async def test_a_repository_never_pushed_pauses_a_year_after_creation(
    client, user, app, github
) -> None:
    await sync(app, github, repo_node("new", pushedAt=None))

    row = (await client.get("/api/repos")).json()[0]

    assert row["alerts_pause_at"].startswith("2026-01-10T09:00:00")


async def test_the_dashboard_needs_a_login(new_client, user) -> None:
    async with new_client() as stranger:
        for path in ("/api/repos", "/api/features", "/api/status"):
            assert (await stranger.get(path)).status_code == 401


async def test_a_page_switched_off_is_gone_from_the_api(client, user) -> None:
    off = await client.put("/api/features/page.repos", json={"enabled": False})
    assert off.json()["enabled"] is False

    response = await client.get("/api/repos")

    assert (response.status_code, response.json()["detail"]) == (404, "feature_off")


@pytest.fixture
def tunable(monkeypatch):
    """A rule with thresholds, alongside the real features."""
    rule = Feature("rule.test", "rule", jobs=("repos",), default=False, params={"days": 30})
    monkeypatch.setattr(features, "FEATURES", (*features.FEATURES, rule))
    monkeypatch.setitem(features.BY_KEY, rule.key, rule)
    return rule


async def test_only_what_differs_from_the_defaults_is_stored(client, user, app, tunable) -> None:
    from github_dashboard.models import Setting

    changed = await client.put(
        "/api/features/rule.test", json={"enabled": True, "params": {"days": 14}}
    )
    assert changed.json() == {
        "key": "rule.test",
        "kind": "rule",
        "enabled": True,
        "default": False,
        "params": {"days": 14},
        "defaults": {"days": 30},
    }
    async with app.state.services.sessionmaker() as db:
        assert (await db.get(Setting, "rule.test")).value == {
            "enabled": True,
            "params": {"days": 14},
        }

    await client.put("/api/features/rule.test", json={"enabled": True, "params": {"days": 30}})
    async with app.state.services.sessionmaker() as db:
        assert (await db.get(Setting, "rule.test")).value == {"enabled": True}

    await client.put("/api/features/rule.test", json={"enabled": False})
    async with app.state.services.sessionmaker() as db:
        assert await db.get(Setting, "rule.test") is None
    listed = {f["key"]: f for f in (await client.get("/api/features")).json()}
    assert listed["rule.test"]["params"] == {"days": 30}


async def test_setting_a_feature_to_its_defaults_stores_nothing(client, user, app) -> None:
    from github_dashboard.models import Setting

    response = await client.put("/api/features/page.repos", json={"enabled": True})

    assert response.json()["enabled"] is True
    async with app.state.services.sessionmaker() as db:
        assert await db.get(Setting, "page.repos") is None


async def test_a_threshold_left_over_from_an_older_release_is_ignored(
    client, user, app, tunable
) -> None:
    from github_dashboard.models import Setting

    async with app.state.services.sessionmaker() as db:
        db.add(Setting(key="rule.test", value={"params": {"days": 7, "gone": 1}}))
        await db.commit()

    listed = {f["key"]: f for f in (await client.get("/api/features")).json()}

    assert listed["rule.test"]["params"] == {"days": 7}


@pytest.mark.parametrize("params", [{"weeks": 2}, {"days": "14"}, {"days": 1.5}])
async def test_a_bad_threshold_is_refused(client, user, tunable, params) -> None:
    response = await client.put("/api/features/rule.test", json={"enabled": True, "params": params})

    assert response.status_code == 422
    assert response.json()["detail"] == "invalid"


async def test_an_unknown_feature_is_not_found(client, user) -> None:
    assert (await client.put("/api/features/page.nope", json={"enabled": True})).status_code == 404


async def test_the_status_reports_jobs_rate_and_token(client, user, app, github) -> None:
    headers = {
        "x-ratelimit-limit": "5000",
        "x-ratelimit-remaining": "4000",
        "x-ratelimit-reset": "1796000000",
        "x-ratelimit-resource": "graphql",
        "github-authentication-token-expiration": "2027-03-01 10:00:00 UTC",
    }
    github.graphql.append(reply(200, {"data": repos_page([repo_node("a")])}, headers))
    await app.state.services.collector.run("repos")

    status = (await client.get("/api/status")).json()

    assert (status["owner"], status["configured"], status["collector_enabled"]) == (
        "octo",
        True,
        False,
    )
    assert (status["packages_token"], status["heartbeat"]) == (False, False)
    assert status["token_expires_at"].startswith("2027-03-01T10:00:00")
    assert status["rate"] == [
        {
            "resource": "graphql",
            "limit": 5000,
            "remaining": 4000,
            "reset": datetime.fromtimestamp(1796000000, UTC).isoformat().replace("+00:00", "Z"),
        }
    ]
    jobs = {job["name"]: job for job in status["jobs"]}
    assert jobs["repos"]["needed"] is True
    assert jobs["repos"]["last_success_at"] is not None
    assert jobs["snapshot"] == {
        "name": "snapshot",
        "every": 900.0,
        "needed": True,
        "last_started_at": None,
        "last_success_at": None,
        "last_error_at": None,
        "last_error": None,
        "failures": 0,
    }


async def test_the_status_without_a_token(new_client, settings, sender) -> None:
    from github_dashboard.api.app import create_app
    from github_dashboard.models import Base

    settings.github_token = None
    application = create_app(settings, sender)
    async with application.router.lifespan_context(application):
        async with application.state.services.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        import httpx
        from conftest import PASSWORD
        from jigkit.web import WRITE_HEADER

        from github_dashboard.auth import WRITE_HEADER_VALUE

        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://t.test",
            headers={WRITE_HEADER: WRITE_HEADER_VALUE},
        ) as browser:
            await browser.post("/api/setup", json={"name": "A", "login": "a", "password": PASSWORD})
            status = (await browser.get("/api/status")).json()

    assert (status["configured"], status["token_expires_at"], status["rate"]) == (False, None, [])
    assert [job["name"] for job in status["jobs"]] == ["findings", "digest", "snapshot"]


async def test_refresh_wakes_the_collector(client, user, app) -> None:
    response = await client.post("/api/status/refresh")

    assert response.status_code == 202
    assert app.state.services.collector.wake.is_set()
