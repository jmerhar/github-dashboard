"""A stream of Server-Sent Events telling an open page that the collector stored something."""

import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from ...events import Broadcaster, next_changes
from ..deps import ServicesDep, get_session

# Every route needs a login.
router = APIRouter(tags=["events"], dependencies=[Depends(get_session)])

#: Seconds between comments on an idle stream, which keep proxies from closing it.
KEEPALIVE = 15.0
#: How long the browser waits before reconnecting a dropped stream, in milliseconds.
RETRY_MS = 5000


async def stream(events: Broadcaster) -> AsyncIterator[str]:
    """The stream's lines: a ``changed`` message naming the jobs after each burst of them, and
    a comment whenever ``KEEPALIVE`` passes without one."""
    yield f"retry: {RETRY_MS}\n\n"
    with events.subscribe() as queue:
        while True:
            changed = await next_changes(queue, KEEPALIVE)
            yield f"data: {json.dumps({'changed': changed})}\n\n" if changed else ": idle\n\n"


@router.get(
    "/events",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def events(services: ServicesDep) -> StreamingResponse:
    """Server-Sent Events: ``{"changed": [job, ...]}`` whenever collector jobs have stored
    something, so the page can read its data again."""
    return StreamingResponse(
        stream(services.collector.events),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
