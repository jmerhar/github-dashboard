"""GitHub's webhook: the side app that receives a GitHub App's deliveries, and what each asks for.

The side app is served on its own port (``WEBHOOK_PORT``) by jigkit's ``SideServer``, so a
deployment can publish that one route and nothing else. Its only route is
``POST /hooks/github``. A delivery is believed only when its ``X-Hub-Signature-256`` is the
HMAC-SHA256 of the body under ``GITHUB_WEBHOOK_SECRET``.

A delivery is answered at once. What it asks for is merged into the collector's pending
refresh, which the collector's ``webhook`` job carries out a few seconds later, so the burst of
events one push sets off becomes one refresh.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from jigkit.db import session_scope
from jigkit.ratelimit import RateLimiter
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from .models import WebhookDelivery

if TYPE_CHECKING:
    from .api.deps import Services

#: The one route the side app serves.
HOOK_PATH = "/hooks/github"
#: The largest body read. GitHub caps deliveries at 25 MB, but the events the dashboard takes
#: are a few kilobytes; a large push is the biggest and stays well under this.
MAX_BODY = 5 * 1024 * 1024
#: Each sender's request budget: a sustained rate per second, and a burst on top. Dependabot
#: opening pull requests across every repository sets off a few hundred deliveries at once.
RATE, BURST = 10.0, 300
#: Deliveries kept for the status page.
KEPT = 500

ACCEPTED, IGNORED, BAD_SIGNATURE = "accepted", "ignored", "bad_signature"

#: Events that change what the repositories job reads: pull requests, reviews, check state, open
#: issues and the latest release.
REPOS_EVENTS = frozenset(
    {"push", "pull_request", "pull_request_review", "status", "check_suite", "issues", "release"}
)
WORKFLOW_DIR = ".github/workflows/"


@dataclass
class Refresh:
    """What the collector should read again: every repository, and the workflows and runs of
    the repositories named."""

    repos: bool = False
    workflows: set[str] = field(default_factory=set)
    runs: set[str] = field(default_factory=set)

    def __bool__(self) -> bool:
        return self.repos or bool(self.workflows) or bool(self.runs)

    def merge(self, other: Refresh) -> None:
        """Add what ``other`` asks for."""
        self.repos = self.repos or other.repos
        self.workflows |= other.workflows
        self.runs |= other.runs


def verify(secret: str, body: bytes, signature: str | None) -> bool:
    """Whether ``signature`` is ``sha256=`` and the HMAC-SHA256 of ``body`` under ``secret``."""
    if not signature or not signature.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature.removeprefix("sha256="), expected)


def _own(full_name: Any, owner: str) -> str | None:
    """The repository's name when ``full_name`` (``owner/name``) is one of ``owner``'s."""
    if not isinstance(full_name, str) or "/" not in full_name:
        return None
    account, name = full_name.split("/", 1)
    return name if account.lower() == owner.lower() else None


def _touches_workflows(payload: dict[str, Any], repository: dict[str, Any]) -> bool:
    """Whether a push to the default branch added, changed or removed a workflow file."""
    if payload.get("ref") != f"refs/heads/{repository.get('default_branch')}":
        return False
    for commit in payload.get("commits") or []:
        for key in ("added", "modified", "removed"):
            if any(str(path).startswith(WORKFLOW_DIR) for path in commit.get(key) or []):
                return True
    return False


def plan(event: str, payload: dict[str, Any], owner: str) -> tuple[Refresh, str | None]:
    """What a delivery of ``event`` asks the collector to read again, and the owner's repository
    it is about. An event about someone else's repository, or one the dashboard has no use for
    (``ping`` among them), asks for nothing."""
    repository = payload.get("repository")
    name = None
    if isinstance(repository, dict):
        name = _own(repository.get("full_name"), owner)
        if name is None:
            return Refresh(), None
    if event == "installation_repositories":
        added = (
            _own(item.get("full_name"), owner) for item in payload.get("repositories_added") or []
        )
        return Refresh(repos=True, workflows={n for n in added if n}), None
    if event == "installation":
        return Refresh(repos=True), None
    if name is None:
        return Refresh(), None
    assert isinstance(repository, dict)
    if event == "push":
        return Refresh(
            repos=True, workflows={name} if _touches_workflows(payload, repository) else set()
        ), name
    if event in REPOS_EVENTS:
        return Refresh(repos=True), name
    if event == "workflow_run":
        return Refresh(repos=True, runs={name}), name
    if event == "repository":
        return Refresh(repos=True, workflows={name}), name
    return Refresh(), name


async def last_delivery(db: AsyncSession) -> datetime | None:
    """When the newest signed delivery arrived, whatever it asked for."""
    return await db.scalar(
        select(func.max(WebhookDelivery.received_at)).where(
            WebhookDelivery.outcome != BAD_SIGNATURE
        )
    )


async def _seen(db: AsyncSession, delivery: str) -> bool:
    """Whether a delivery with this id was already taken; a refused one does not count, so a
    forged request cannot claim a real delivery's id."""
    if not delivery:
        return False
    found = await db.scalar(
        select(WebhookDelivery.id)
        .where(WebhookDelivery.delivery == delivery, WebhookDelivery.outcome != BAD_SIGNATURE)
        .limit(1)
    )
    return found is not None


async def _record(
    db: AsyncSession, delivery: str, event: str, repo: str | None, outcome: str
) -> None:
    """Keep the delivery, and drop all but the newest ``KEPT``."""
    db.add(WebhookDelivery(delivery=delivery[:100], event=event[:50], repo=repo, outcome=outcome))
    await db.flush()
    oldest_kept = (
        select(WebhookDelivery.id).order_by(WebhookDelivery.id.desc()).offset(KEPT - 1).limit(1)
    ).scalar_subquery()
    await db.execute(delete(WebhookDelivery).where(WebhookDelivery.id < oldest_kept))


def create_side_app(services: Services) -> Starlette:
    """The application the webhook port serves: ``POST /hooks/github`` and nothing else."""
    settings = services.settings
    secret = settings.github_webhook_secret or ""
    owner = settings.github_owner or ""
    limiter = RateLimiter(rate=RATE, burst=BURST)

    async def receive(request: Request) -> PlainTextResponse:
        if not limiter.allow(request.client.host if request.client else "unknown"):
            return PlainTextResponse("too many requests", 429)
        length = request.headers.get("content-length", "")
        if not length.isdigit():
            return PlainTextResponse("length required", 411)
        if int(length) > MAX_BODY:
            return PlainTextResponse("too large", 413)
        body = await request.body()
        event = request.headers.get("x-github-event", "")
        delivery = request.headers.get("x-github-delivery", "")
        if not verify(secret, body, request.headers.get("x-hub-signature-256")):
            async with session_scope(services.sessionmaker) as db:
                await _record(db, delivery, event, None, BAD_SIGNATURE)
            return PlainTextResponse("bad signature", 401)
        try:
            payload = json.loads(body)
        except ValueError:
            return PlainTextResponse("not JSON", 400)
        refresh, repo = plan(event, payload if isinstance(payload, dict) else {}, owner)
        async with session_scope(services.sessionmaker) as db:
            if await _seen(db, delivery):
                return PlainTextResponse("duplicate", 200)
            await _record(db, delivery, event, repo, ACCEPTED if refresh else IGNORED)
        if refresh:
            services.collector.queue(refresh)
        return PlainTextResponse(ACCEPTED if refresh else IGNORED, 202)

    return Starlette(routes=[Route(HOOK_PATH, receive, methods=["POST"])])
