"""The Attention page: findings, and snoozing or acknowledging them."""

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select

from ... import features
from ...findings import muted
from ...models import Finding, Repo, utcnow
from ...rules import SEVERITIES
from ..deps import DbDep, get_session, require_feature
from ..schemas import FindingOut, FindingsOut, SnoozeIn

router = APIRouter(
    prefix="/findings",
    tags=["findings"],
    # A login first, then the page's switch.
    dependencies=[Depends(get_session), Depends(require_feature("page.attention"))],
)

#: How long a resolved finding stays on the page.
RESOLVED_SHOWN = timedelta(days=1)


@router.get("")
async def list_findings(db: DbDep) -> FindingsOut:
    """Open findings, the most severe and then the oldest first; hidden ones; and those
    resolved within the last day, the latest first."""
    now = utcnow()
    rows = await db.execute(
        select(Finding).where(
            (Finding.resolved_at.is_(None)) | (Finding.resolved_at > now - RESOLVED_SHOWN)
        )
    )
    shown, hidden, resolved = [], [], []
    for row in rows.scalars():
        if row.resolved_at is not None:
            resolved.append(row)
        elif muted(row, now):
            hidden.append(row)
        else:
            shown.append(row)
    forks = set((await db.execute(select(Repo.name).where(Repo.fork.is_(True)))).scalars())

    def out(row: Finding) -> FindingOut:
        feature = features.BY_KEY.get(row.rule)
        return FindingOut.model_validate(row).model_copy(
            update={"fork": row.repo in forks, "category": feature.category if feature else None}
        )

    order = lambda row: (SEVERITIES.index(row.severity), row.first_seen_at, row.key)  # noqa: E731
    return FindingsOut(
        open=[out(row) for row in sorted(shown, key=order)],
        muted=[out(row) for row in sorted(hidden, key=order)],
        resolved=[
            out(row) for row in sorted(resolved, key=lambda row: row.resolved_at, reverse=True)
        ],
    )


async def _open(db: DbDep, finding_id: int) -> Finding:
    row = await db.get(Finding, finding_id)
    if row is None or row.resolved_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not_found")
    return row


@router.post("/{finding_id}/snooze")
async def snooze(finding_id: int, body: SnoozeIn, db: DbDep) -> FindingOut:
    """Hide a finding for some days."""
    row = await _open(db, finding_id)
    row.snoozed_until = utcnow() + timedelta(days=body.days)
    return FindingOut.model_validate(row)


@router.post("/{finding_id}/acknowledge")
async def acknowledge(finding_id: int, db: DbDep) -> FindingOut:
    """Hide a finding until it resolves or grows more severe."""
    row = await _open(db, finding_id)
    row.acknowledged_at = utcnow()
    return FindingOut.model_validate(row)


@router.post("/{finding_id}/restore")
async def restore(finding_id: int, db: DbDep) -> FindingOut:
    """Show a snoozed or acknowledged finding again."""
    row = await _open(db, finding_id)
    row.snoozed_until = None
    row.acknowledged_at = None
    return FindingOut.model_validate(row)
