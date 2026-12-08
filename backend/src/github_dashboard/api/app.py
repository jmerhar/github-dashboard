"""The application factory."""

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx2
from fastapi import FastAPI, Request
from jigkit.logging import configure_logging
from jigkit.notify import Sender
from jigkit.web import (
    SideServer,
    health_router,
    install_security_headers,
    install_write_guard,
    manifest_router,
    mount_spa,
)
from sqlalchemy import text

from .. import __summary__, __version__, webhook
from ..auth import WRITE_HEADER_VALUE
from ..config import Settings, get_settings
from .deps import build_services
from .routers import (
    account,
    auth,
    ci,
    events,
    features,
    findings,
    passkeys,
    pulls,
    repos,
    setup,
    status,
)

API_PREFIX = "/api"
#: The app's name and description, for its manifest.
APP_NAME = "GitHub Dashboard"
WORDS = {"en": (APP_NAME, __summary__)}
#: The splash screen behind the icon while the app opens, and the colour of the system bars.
BACKGROUND = "#f6f8fa"
THEME = "#1f2328"


def create_app(
    settings: Settings | None = None,
    sender: Sender | None = None,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> FastAPI:
    """Build the application for ``settings``, or the environment's when none are given.

    ``sender`` delivers notifications; Apprise unless a test passes its own. ``transport``
    carries the requests to GitHub and the push monitor; the network unless a test passes one.

    With ``WEBHOOK_PORT`` set, a second listener on that port serves only GitHub's webhook,
    for the lifespan of this one; it is kept as ``app.state.side``.
    """
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Again here, since a reloading development server runs the application in a process of
        # its own that never runs __main__.
        configure_logging(settings)
        services = build_services(settings, sender, transport)
        app.state.services = services
        heartbeat = services.collector.heartbeat
        beating = asyncio.create_task(heartbeat.run()) if heartbeat else None
        services.collector.start()
        side = None
        if settings.webhook_port is not None:
            side = SideServer(
                webhook.create_side_app(services), settings, port=settings.webhook_port
            )
            await side.start()
        app.state.side = side
        try:
            yield
        finally:
            if side is not None:
                await side.stop()
            await services.collector.stop()
            if beating is not None:
                beating.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await beating
            await services.http.aclose()
            await services.engine.dispose()

    app = FastAPI(
        title="GitHub Dashboard",
        summary=__summary__,
        version=__version__,
        lifespan=lifespan,
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=None,
        openapi_url=f"{API_PREFIX}/openapi.json",
    )
    app.include_router(
        health_router(check_database, version=__version__, revision=settings.revision),
        prefix=API_PREFIX,
    )
    # Each route asks for the session itself (SessionDep, or get_session on its router); setup
    # and the two logins are the only routes open without one.
    modules = (setup, auth, passkeys, account, features, findings, pulls, repos, ci, status, events)
    for module in modules:
        app.include_router(module.router, prefix=API_PREFIX)
    # Every write needs the interface's header and, with an Origin, the app's own; with the
    # SameSite=Lax session cookie this is the second of two locks against cross-site writes.
    install_write_guard(
        app, value=WRITE_HEADER_VALUE, public_url=settings.public_url, prefix=API_PREFIX
    )
    install_security_headers(app)
    app.include_router(manifest_router(WORDS, background_color=BACKGROUND, theme_color=THEME))
    mount_spa(app, settings.static_dir, api_prefix=API_PREFIX)
    return app


async def check_database(request: Request) -> None:
    """Run a trivial query, raising if the database cannot answer."""
    async with request.app.state.services.engine.connect() as connection:
        await connection.execute(text("SELECT 1"))
