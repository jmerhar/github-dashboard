"""What the dashboard sends: a message as soon as something urgent appears, and a daily digest.

Both go to ``NOTIFY_URL`` through Apprise. A finding that is snoozed or acknowledged is left out
of both. The digest runs once a day from its time, says what is open by severity, and what
appeared and resolved since the last one; it is skipped on a day with nothing open and nothing
changed, unless set to go out every day.
"""

from __future__ import annotations

import logging
from datetime import datetime, time

from jigkit.db import session_scope
from jigkit.notify import Sender
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .findings import muted
from .models import Finding
from .rules import SEVERITIES

logger = logging.getLogger(__name__)

TITLE = "GitHub Dashboard"
HEADINGS = {"urgent": "Urgent", "warn": "Warnings", "info": "For information"}


def line(row: Finding) -> str:
    """One finding as a line of a message."""
    where = f"{row.repo}: " if row.repo else ""
    link = f"\n  {row.url}" if row.url else ""
    return f"- {where}{row.title}{link}"


async def send_urgent(
    sessionmaker: async_sessionmaker[AsyncSession],
    sender: Sender,
    url: str,
    now: datetime,
    public_url: str | None,
) -> int:
    """Send one message for every urgent finding not notified yet and not muted, then mark
    them notified. Returns how many it covered; nothing is marked when sending fails, so the
    next round tries again.

    The database is read, then released while the message is sent, and written in a new
    transaction afterwards, so a slow notification service never holds the database locked.
    """
    async with sessionmaker() as db:
        rows = await db.execute(
            select(Finding).where(
                Finding.resolved_at.is_(None),
                Finding.severity == "urgent",
                Finding.notified_at.is_(None),
            )
        )
        due = [row for row in rows.scalars() if not muted(row, now)]
        if not due:
            return 0
        ids = [row.id for row in due]
        title = f"{TITLE}: {due[0].repo + ': ' if due[0].repo else ''}{due[0].title}"
        if len(due) > 1:
            title = f"{TITLE}: {len(due)} urgent findings"
        body = "\n".join(line(row) for row in due) + _footer(public_url)
    if not await sender.send([url], title, body):
        logger.warning("the urgent notification could not be sent; trying again next round")
        return 0
    async with session_scope(sessionmaker) as db:
        await db.execute(update(Finding).where(Finding.id.in_(ids)).values(notified_at=now))
    return len(ids)


def digest_due(now_local: datetime, at: str, last: datetime | None, zone) -> bool:
    """Whether today's digest is due: its time has passed and none went out today."""
    try:
        when = time.fromisoformat(at)
    except ValueError:
        logger.warning("unreadable digest time %r; using 08:00", at)
        when = time(8)
    if now_local.time() < when:
        return False
    return last is None or last.astimezone(zone).date() < now_local.date()


async def digest_message(
    db: AsyncSession, now: datetime, since: datetime | None, always: bool, public_url: str | None
) -> tuple[str, str] | None:
    """Today's digest as a title and a body, or None on a day with nothing open and nothing
    resolved, unless it goes out every day."""
    rows = list((await db.execute(select(Finding))).scalars())
    open_rows = [r for r in rows if r.resolved_at is None and not muted(r, now)]
    new = [r for r in open_rows if since is None or r.first_seen_at > since]
    resolved = [r for r in rows if r.resolved_at is not None and since and r.resolved_at > since]
    if not open_rows and not resolved and not always:
        return None
    counts = {s: sum(1 for r in open_rows if r.severity == s) for s in SEVERITIES}
    title = f"{TITLE}: " + (
        ", ".join(f"{n} {HEADINGS[s].lower()}" for s, n in counts.items() if n) or "all clear"
    )
    parts = []
    for severity in SEVERITIES:
        group = [r for r in open_rows if r.severity == severity]
        if group:
            parts.append(f"{HEADINGS[severity]}:\n" + "\n".join(line(r) for r in group))
    if new:
        parts.append(f"New since the last digest: {len(new)}")
    if resolved:
        parts.append("Resolved:\n" + "\n".join(line(r) for r in resolved))
    if not parts:
        parts.append("Nothing needs attention.")
    return title, "\n\n".join(parts) + _footer(public_url)


def _footer(public_url: str | None) -> str:
    return f"\n\n{public_url}" if public_url else ""
