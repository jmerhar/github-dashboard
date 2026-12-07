"""The nightly copy of the database."""

from datetime import datetime

from github_dashboard.backups import snapshot_if_due


def at(day: str, clock: str, settings) -> datetime:
    return datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=settings.zone)


async def test_a_copy_is_made_once_a_night_after_its_time(app, settings) -> None:
    engine = app.state.services.engine

    assert await snapshot_if_due(settings, engine, at("2026-12-01", "03:29", settings)) is None
    made = await snapshot_if_due(settings, engine, at("2026-12-01", "03:30", settings))
    assert made == settings.data_dir / "backups" / "github-dashboard-2026-12-01.db"
    assert made.stat().st_size > 0
    assert await snapshot_if_due(settings, engine, at("2026-12-01", "23:00", settings)) is None


async def test_the_oldest_copies_are_pruned_and_a_partial_one_replaced(app, settings) -> None:
    settings.snapshots_kept = 2
    engine = app.state.services.engine
    folder = settings.data_dir / "backups"
    folder.mkdir()
    (folder / "github-dashboard-2026-12-03.partial").write_text("interrupted")

    for day in ("2026-12-01", "2026-12-02", "2026-12-03"):
        await snapshot_if_due(settings, engine, at(day, "04:00", settings))

    assert sorted(path.name for path in folder.iterdir()) == [
        "github-dashboard-2026-12-02.db",
        "github-dashboard-2026-12-03.db",
    ]


async def test_the_collector_runs_the_snapshot_in_local_time(app, settings) -> None:
    collector = app.state.services.collector
    collector.now = lambda: datetime.fromisoformat("2026-12-05T03:00:00+00:00")
    settings.snapshot_at = "03:30"
    settings.timezone = "Europe/Lisbon"  # UTC+0 in winter: 03:00, not yet due

    assert await collector.run("snapshot")
    assert not (settings.data_dir / "backups").exists()

    settings.timezone = "Europe/Amsterdam"  # 04:00 there: due
    assert await collector.run("snapshot")
    assert (settings.data_dir / "backups" / "github-dashboard-2026-12-05.db").exists()
