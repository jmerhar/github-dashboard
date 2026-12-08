"""The application as a whole: the health check, the write guard and the built interface."""

from pathlib import Path

import httpx

from github_dashboard.api.app import create_app
from github_dashboard.config import Settings

BASE_URL = "http://github-dashboard.test"


async def test_the_health_check_queries_the_database(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/health")

    assert response.status_code == 200
    assert response.json()["database"] == "connected"


async def test_the_manifest_adds_the_app_to_a_home_screen(new_client) -> None:
    async with new_client() as browser:
        response = await browser.get("/manifest.webmanifest")

    assert response.status_code == 200
    assert response.json()["name"] == "GitHub Dashboard"
    assert response.json()["lang"] == "en"
    assert response.json()["icons"][0]["src"] == "/icons/icon-192.png"


async def test_a_write_without_the_header_is_refused(new_client, user) -> None:
    async with new_client(write_header=False) as browser:
        response = await browser.post("/api/status/refresh")

    assert (response.status_code, response.json()["detail"]) == (403, "missing_write_header")


async def test_the_built_interface_is_served_beside_the_api(data_dir: Path) -> None:
    web = data_dir / "web"
    web.mkdir()
    (web / "index.html").write_text("<html>GitHub Dashboard</html>")
    app = create_app(Settings(data_dir=data_dir, static_dir=web))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as browser:
        response = await browser.get("/repos")

    assert response.text == "<html>GitHub Dashboard</html>"


def test_the_schema_export_builds_the_app(tmp_path: Path) -> None:
    from github_dashboard.api.schema import build_app

    assert "/api/repos" in build_app(tmp_path).openapi()["paths"]


def test_serving_bounds_the_shutdown_an_open_event_stream_would_hold(monkeypatch) -> None:
    from github_dashboard import __main__ as entry

    served: dict = {}
    monkeypatch.setattr(entry, "configure_logging", lambda _level: None)
    monkeypatch.setattr(
        entry, "serve", lambda _factory, _settings, **options: served.update(options)
    )

    entry.main(["--reload"])

    assert served == {"reload": True, "timeout_graceful_shutdown": entry.SHUTDOWN_GRACE}


async def test_the_log_goes_to_a_file_in_the_data_directory(settings, sender, data_dir) -> None:
    import logging

    application = create_app(settings, sender)
    async with application.router.lifespan_context(application):
        logging.getLogger("github_dashboard.test").warning("written to the file")
    log = data_dir / "logs" / "github-dashboard.log"
    assert "written to the file" in log.read_text()

    settings.log_to_file = False
    quiet = create_app(settings, sender)
    log.unlink()
    async with quiet.router.lifespan_context(quiet):
        logging.getLogger("github_dashboard.test").warning("stream only")
    assert not log.exists()
