"""Runtime configuration, read from the environment.

Built on jigkit's ``AppSettings``, which supplies the data directory, the database URL, the log
level, ``PUBLIC_URL``, ``COOKIE_SECURE``, ``FORWARDED_ALLOW_IPS``, ``TZ`` and ``REVISION``, and
the rules every app shares: a blank variable means unset, and a secret can be given as ``X`` or
``X_FILE`` but not both.
"""

from functools import lru_cache
from pathlib import Path
from typing import Self

from jigkit.settings import AppSettings
from pydantic import model_validator


class Settings(AppSettings):
    """Everything the application reads from its environment."""

    database_filename = "github-dashboard.db"
    log_filename = "github-dashboard.log"

    login_attempts_per_minute: int = 10

    # Where notifications go, as an Apprise URL (mailto://, signal://, ntfy:// and many more). It
    # can carry a password, so it can instead be read from a file, such as a Docker secret.
    notify_url: str | None = None
    notify_url_file: Path | None = None

    #: The account or organisation whose repositories the dashboard watches.
    github_owner: str | None = None
    #: A read-only fine-grained token covering the owner's repositories.
    github_token: str | None = None
    github_token_file: Path | None = None
    #: A classic token with only ``read:packages``, for container images; fine-grained tokens
    #: cannot use the Packages API. Optional: without it, image versions come from release tags.
    github_packages_token: str | None = None
    github_packages_token_file: Path | None = None
    #: The REST and GraphQL API's root; GitHub Enterprise Server has its own.
    github_api_url: str = "https://api.github.com"

    #: A push monitor's URL, called after each round of the collector that fully succeeded. It
    #: carries the monitor's token, so it can be read from a file.
    heartbeat_url: str | None = None
    heartbeat_url_file: Path | None = None

    #: The port of a second listener that serves only GitHub's webhook, ``POST /hooks/github``,
    #: so that one route can be published without the rest. Unset, there is no webhook.
    webhook_port: int | None = None
    #: The secret the GitHub App signs its deliveries with; required with ``webhook_port``.
    github_webhook_secret: str | None = None
    github_webhook_secret_file: Path | None = None

    #: When the nightly copy of the database is made (local time, HH:MM), and how many are kept.
    snapshot_at: str = "03:30"
    snapshots_kept: int = 7

    @model_validator(mode="after")
    def _webhook_needs_secret(self) -> Self:
        """Refuse a webhook port without a secret: an unverified public route would take
        anyone's deliveries."""
        if self.webhook_port is not None and not self.github_webhook_secret:
            raise ValueError("WEBHOOK_PORT needs GITHUB_WEBHOOK_SECRET or its _FILE")
        return self


@lru_cache
def get_settings() -> Settings:
    """The process-wide settings, read once."""
    return Settings()
