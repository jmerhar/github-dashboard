"""Run the application with uvicorn, through jigkit, or check the configured tokens::

    python -m github_dashboard [--reload]
    python -m github_dashboard probe [REPO]

jigkit's ``serve`` keeps the logging configured here (the stream, and a rotating file in the data
directory) instead of uvicorn's own handlers, and
believes X-Forwarded-For and X-Forwarded-Proto only from ``FORWARDED_ALLOW_IPS``: they decide
the client address the login throttle counts and the session cookie's Secure flag.
"""

import asyncio
import sys

from jigkit.logging import configure_logging
from jigkit.web import serve

from .config import get_settings
from .github.probe import run_probe

#: Seconds requests in flight get to finish on shutdown. An open page's event stream never
#: finishes on its own, so without a bound it would hold the shutdown until the process is killed.
SHUTDOWN_GRACE = 3


def main(argv: list[str] | None = None) -> None:
    """Serve the application, reloading on source changes when asked to, or run ``probe``."""
    args = argv if argv is not None else sys.argv[1:]
    settings = get_settings()
    configure_logging(settings)
    if args[:1] == ["probe"]:
        sys.exit(asyncio.run(run_probe(settings, args[1] if len(args) > 1 else None)))
    serve(
        "github_dashboard.api.app:create_app",
        settings,
        reload="--reload" in args,
        timeout_graceful_shutdown=SHUTDOWN_GRACE,
    )


if __name__ == "__main__":
    main()
