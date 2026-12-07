"""The collector's status, and the refresh button."""

from fastapi import APIRouter, Depends, status
from sqlalchemy import select

from ... import features
from ...collect import INTERVALS
from ...models import SyncState
from ..deps import DbDep, ServicesDep, get_session
from ..schemas import JobOut, RateOut, StatusOut

# Every route needs a login.
router = APIRouter(prefix="/status", tags=["status"], dependencies=[Depends(get_session)])


@router.get("")
async def collector_status(db: DbDep, services: ServicesDep) -> StatusOut:
    """Each job's last run, the rate limit left, and what is configured."""
    settings = services.settings
    collector = services.collector
    states = {row.job: row for row in (await db.execute(select(SyncState))).scalars()}
    needed = features.needed_jobs(await features.load(db)) | {"snapshot"}
    github = collector.github
    return StatusOut(
        owner=settings.github_owner,
        configured=github is not None,
        packages_token=bool(settings.github_packages_token),
        heartbeat=collector.heartbeat is not None,
        collector_enabled=settings.scheduler_enabled,
        token_expires_at=github.token_expires_at if github else None,
        rate=[
            RateOut(resource=name, limit=r.limit, remaining=r.remaining, reset=r.reset)
            for name, r in sorted((github.rate if github else {}).items())
        ],
        jobs=[_job(name, states.get(name), name in needed) for name in collector.jobs],
    )


@router.post("/refresh", status_code=status.HTTP_202_ACCEPTED)
async def refresh(services: ServicesDep) -> None:
    """Run every collector job now, rather than when it is next due."""
    services.collector.refresh()


def _job(name: str, state: SyncState | None, needed: bool) -> JobOut:
    return JobOut(
        name=name,
        every=INTERVALS[name],
        needed=needed,
        last_started_at=state.last_started_at if state else None,
        last_success_at=state.last_success_at if state else None,
        last_error_at=state.last_error_at if state else None,
        last_error=state.last_error if state else None,
        failures=state.failures if state else 0,
    )
