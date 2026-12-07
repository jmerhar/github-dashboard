"""Request dependencies and the services the application holds for its lifetime."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Annotated

import httpx2
from fastapi import Depends, HTTPException, Request, status
from jigkit.auth import LoginThrottle
from jigkit.auth.passkeys import Ceremonies
from jigkit.db import create_engine, create_sessionmaker, session_scope
from jigkit.heartbeat import Heartbeat
from jigkit.notify import AppriseSender, Sender
from jigkit.refusals import NOT_AUTHENTICATED
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from .. import features
from ..auth import SESSION_COOKIE, SESSIONS
from ..collect import Collector
from ..config import Settings
from ..github.client import GitHub
from ..models import Session


@dataclass
class Services:
    """What the application builds once at startup and closes at shutdown."""

    settings: Settings
    engine: AsyncEngine
    sessionmaker: async_sessionmaker[AsyncSession]
    throttle: LoginThrottle
    sender: Sender
    #: The HTTP client GitHub's API and the heartbeat share, closed at shutdown.
    http: httpx2.AsyncClient
    collector: Collector
    #: Passkey challenges waiting for the authenticator's answer.
    ceremonies: Ceremonies = field(default_factory=Ceremonies)
    #: Held while the first account is made, so two browsers racing through setup cannot both
    #: make one.
    setup_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


#: The most often the heartbeat calls its monitor, in seconds.
HEARTBEAT_INTERVAL = 60.0


def build_services(
    settings: Settings,
    sender: Sender | None = None,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> Services:
    """Build the services for ``settings``. Opens no connection until one is used.

    ``transport`` carries the HTTP requests to GitHub and the push monitor; tests pass a mock.
    """
    engine = create_engine(settings.resolved_database_url)
    sessionmaker = create_sessionmaker(engine)
    http = httpx2.AsyncClient(transport=transport)
    github = (
        GitHub(http, settings.github_token, api_url=settings.github_api_url)
        if settings.github_token and settings.github_owner
        else None
    )
    heartbeat = (
        Heartbeat(http, settings.heartbeat_url, interval_seconds=HEARTBEAT_INTERVAL)
        if settings.heartbeat_url
        else None
    )
    sender = sender or AppriseSender()
    return Services(
        settings=settings,
        engine=engine,
        sessionmaker=sessionmaker,
        throttle=LoginThrottle(settings.login_attempts_per_minute),
        sender=sender,
        http=http,
        collector=Collector(settings, engine, sessionmaker, github, heartbeat, sender),
    )


def get_services(request: Request) -> Services:
    """The services the running application was started with."""
    return request.app.state.services


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    """A session for one request, committed when the handler succeeds and rolled back if not."""
    async with session_scope(get_services(request).sessionmaker) as session:
        yield session


ServicesDep = Annotated[Services, Depends(get_services)]
# Function scope commits before the response is sent, so a client that acts on a response (the
# session cookie from a login, the id of a new note) finds what it describes already stored.
DbDep = Annotated[AsyncSession, Depends(get_db, scope="function")]


async def get_session(request: Request, db: DbDep) -> Session:
    """The browser's live session; without one the request is refused with 401."""
    token = request.cookies.get(SESSION_COOKIE)
    session = await SESSIONS.find(db, token) if token else None
    if session is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, NOT_AUTHENTICATED)
    return session


SessionDep = Annotated[Session, Depends(get_session)]


def client_address(request: Request) -> str:
    """The address the login throttle counts: the client uvicorn believes behind its proxies."""
    return request.client.host if request.client else "unknown"


def require_feature(key: str) -> Callable[..., Awaitable[None]]:
    """A dependency that answers 404 ``feature_off`` while the feature ``key`` is switched off,
    so a page that is off is gone from the API as well as the interface."""

    async def check(db: DbDep) -> None:
        if not (await features.load(db))[key].enabled:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "feature_off")

    return check
