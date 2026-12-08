"""The dashboard's own health: a job that stopped succeeding, a spent rate limit, a token
about to expire. Each would leave every other page quietly out of date."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from . import Context, Finding

#: Jobs whose staleness the rule does not judge: the snapshot runs once a night.
UNWATCHED = {"snapshot"}


def health(ctx: Context, params: dict[str, Any]) -> list[Finding]:
    """Urgent findings about the collector itself.

    - a needed job that has kept failing, without a success, for ``stale_minutes`` since its
      first failure, so a job that never succeeded counts as much as one that stopped, and one
      failure of an hourly job is not enough;
    - a rate limit with nothing left before its reset;
    - a token that expires within ``token_days``;
    - a webhook that has delivered nothing signed for ``webhook_hours``, counted from when the
      collector began waiting when nothing has arrived since: a wrong secret, URL or app
      installation, which leaves the dashboard on its slow safety-net polling.
    """
    found = []
    stale = timedelta(minutes=params["stale_minutes"])
    for name, job in sorted(ctx.jobs.items()):
        if name in UNWATCHED or name not in ctx.needed_jobs or not job.failures:
            continue
        since = job.failing_since or job.last_error_at
        if since is None or ctx.now - since >= stale:
            found.append(
                Finding(
                    key=f"collector:job:{name}",
                    rule="rule.collector",
                    severity="urgent",
                    title=f"The {name} job keeps failing",
                    detail=f"{job.failures} failures in a row; the last: {job.last_error}",
                )
            )
    for resource, rate in sorted(ctx.rate.items()):
        if rate.remaining == 0 and rate.reset > ctx.now:
            found.append(
                Finding(
                    key=f"collector:rate:{resource}",
                    rule="rule.collector",
                    severity="urgent",
                    title=f"The {resource} rate limit is spent",
                    detail=f"Nothing can be fetched until {rate.reset:%Y-%m-%d %H:%M} UTC.",
                )
            )
    expires = ctx.token_expires_at
    if expires is not None and expires - ctx.now <= timedelta(days=params["token_days"]):
        found.append(
            Finding(
                key="collector:token",
                rule="rule.collector",
                severity="urgent",
                title="The GitHub token expires soon",
                detail=f"It expires on {expires:%Y-%m-%d}; make a new one and replace it.",
                url="https://github.com/settings/personal-access-tokens",
            )
        )
    if ctx.webhook_since is not None:
        last = ctx.webhook_last or ctx.webhook_since
        if ctx.now - last >= timedelta(hours=params["webhook_hours"]):
            found.append(
                Finding(
                    key="collector:webhook",
                    rule="rule.collector",
                    severity="urgent",
                    title="No webhook deliveries are arriving",
                    detail=(
                        f"Nothing signed since {last:%Y-%m-%d %H:%M} UTC; check the GitHub "
                        "App's webhook URL, its secret, and that it is installed."
                    ),
                    url="https://github.com/settings/apps",
                )
            )
    return found
