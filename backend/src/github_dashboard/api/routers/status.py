"""The collector's status, and the refresh button."""

from datetime import timedelta

from fastapi import APIRouter, Depends, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ... import features, webhook
from ...collect import Collector
from ...models import SyncState, WebhookDelivery
from ..deps import DbDep, ServicesDep, get_session
from ..schemas import JobOut, RateOut, StatusOut, WebhookEventOut, WebhookOut

#: The span the webhook's delivery counts cover.
DAY = timedelta(days=1)

# Every route needs a login.
router = APIRouter(prefix="/status", tags=["status"], dependencies=[Depends(get_session)])


@router.get("")
async def collector_status(db: DbDep, services: ServicesDep) -> StatusOut:
    """Each job's last run and how often it runs, the rate limit left, how the webhook's
    deliveries are arriving, and what is configured."""
    settings = services.settings
    collector = services.collector
    states = {row.job: row for row in (await db.execute(select(SyncState))).scalars()}
    needed = features.needed_jobs(await features.load(db))
    github = collector.github
    every = await collector.intervals()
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
        jobs=[_job(name, every[name], states.get(name), name in needed) for name in collector.jobs],
        webhook=await _webhook(db, collector),
    )


@router.post("/refresh", status_code=status.HTTP_202_ACCEPTED)
async def refresh(services: ServicesDep) -> None:
    """Run every collector job now, rather than when it is next due."""
    services.collector.refresh()


async def _webhook(db: AsyncSession, collector: Collector) -> WebhookOut:
    """The newest delivery, and the last day's by outcome and event."""
    last = await db.scalar(select(WebhookDelivery).order_by(WebhookDelivery.id.desc()).limit(1))
    since = collector.now() - DAY
    rows = await db.execute(
        select(WebhookDelivery.event, WebhookDelivery.outcome, func.count())
        .where(WebhookDelivery.received_at >= since)
        .group_by(WebhookDelivery.event, WebhookDelivery.outcome)
    )
    counts: dict[str, int] = {}
    refused = 0
    for event, outcome, count in rows:
        if outcome == webhook.BAD_SIGNATURE:
            refused += count
        else:
            counts[event] = counts.get(event, 0) + count
    return WebhookOut(
        configured=collector.settings.webhook_port is not None,
        live=await collector.webhooks_live(),
        last_at=last.received_at if last else None,
        last_event=last.event if last else None,
        last_outcome=last.outcome if last else None,
        events=[
            WebhookEventOut(event=event, count=count)
            for event, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        ],
        refused=refused,
    )


def _job(name: str, every: float, state: SyncState | None, needed: bool) -> JobOut:
    return JobOut(
        name=name,
        every=every,
        needed=needed,
        last_started_at=state.last_started_at if state else None,
        last_success_at=state.last_success_at if state else None,
        last_error_at=state.last_error_at if state else None,
        last_error=state.last_error if state else None,
        failures=state.failures if state else 0,
    )
