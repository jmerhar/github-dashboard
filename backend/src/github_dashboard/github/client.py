"""A small client for GitHub's REST and GraphQL APIs.

Every REST read is conditional: the client remembers each URL's ETag and answer, sends
``If-None-Match``, and returns the remembered answer on a 304, which GitHub does not count against
the rate limit. Polling forty repositories every few minutes then costs only what changed.

The client also keeps what the responses say about the token: the rate limit left for each
resource, and the date the token expires, when it has one.
"""

from __future__ import annotations

import logging
import re
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx2

logger = logging.getLogger(__name__)

API_VERSION = "2022-11-28"
TIMEOUT_SECONDS = 30.0
#: The most items a REST list returns per page.
PAGE_SIZE = 100
#: The answers remembered for conditional reads, the least recently used dropped first; enough
#: for every list the collector polls, while lists read once (a run's jobs) age out.
CACHE_SIZE = 2000
_NEXT_LINK = re.compile(r'<([^>]+)>;\s*rel="next"')


class GitHubError(Exception):
    """GitHub refused or failed a request."""

    def __init__(self, status: int, message: str, path: str) -> None:
        super().__init__(f"{path}: {status} {message}".strip())
        self.status = status
        self.message = message
        self.path = path


class NotFound(GitHubError):
    """A 404: the thing is not there, or the token may not see it, or a feature is off."""


class Forbidden(GitHubError):
    """A 403 that is not the rate limit: the token lacks a permission, or a feature is off."""


class RateLimited(GitHubError):
    """The rate limit is spent until its reset."""


@dataclass(frozen=True)
class RateLimit:
    """What is left of one resource's rate limit (``core``, ``graphql``, ``search``)."""

    limit: int
    remaining: int
    reset: datetime


class GitHub:
    """GitHub's API for one token.

    ``http`` is the client the requests go through; the application keeps one for its lifetime,
    and tests give one on a mock transport.
    """

    def __init__(self, http: httpx2.AsyncClient, token: str, *, api_url: str) -> None:
        self._http = http
        self._token = token
        self._root = api_url.rstrip("/")
        #: Each URL's ETag, body and Link header, the Link kept so a 304 still pages on.
        self._etags: OrderedDict[str, tuple[str, Any, str]] = OrderedDict()
        #: The latest rate limit seen for each resource.
        self.rate: dict[str, RateLimit] = {}
        #: When the token expires, from the header GitHub sends with each answer; None for a
        #: token that never expires, or before the first answer.
        self.token_expires_at: datetime | None = None

    def _url(self, path: str) -> str:
        return path if path.startswith("http") else f"{self._root}{path}"

    def _with(self, path: str, params: dict[str, Any]) -> str:
        """The full URL for ``path``, with ``params`` added to any query it already has."""
        return str(httpx2.URL(self._url(path)).copy_merge_params(params))

    def _headers(self, accept: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Accept": accept,
            "X-GitHub-Api-Version": API_VERSION,
        }

    async def _send(
        self, method: str, path: str, *, accept: str, etag: str | None = None, **kwargs: Any
    ) -> httpx2.Response:
        headers = self._headers(accept)
        if etag:
            headers["If-None-Match"] = etag
        try:
            response = await self._http.request(
                method,
                self._url(path),
                headers=headers,
                timeout=TIMEOUT_SECONDS,
                follow_redirects=True,
                **kwargs,
            )
        except httpx2.HTTPError as error:
            # A timeout or a dropped connection, reported like any other failed request.
            raise GitHubError(
                0, str(error) or type(error).__name__, httpx2.URL(self._url(path)).path
            ) from error
        self._note(response)
        if response.status_code >= 400:
            raise _error(response, response.request.url.path)
        return response

    def _note(self, response: httpx2.Response) -> None:
        """Keep what the answer says about the rate limit and the token."""
        headers = response.headers
        if "x-ratelimit-remaining" in headers:
            self.rate[headers.get("x-ratelimit-resource", "core")] = RateLimit(
                limit=int(headers.get("x-ratelimit-limit", "0")),
                remaining=int(headers["x-ratelimit-remaining"]),
                reset=datetime.fromtimestamp(int(headers.get("x-ratelimit-reset", "0")), UTC),
            )
        expiry = headers.get("github-authentication-token-expiration")
        if expiry:
            self.token_expires_at = _parse_expiry(expiry)

    async def get(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        accept: str = "application/vnd.github+json",
    ) -> Any:
        """One REST resource, decoded from JSON; the remembered answer when unchanged."""
        body, _ = await self._conditional(self._with(path, params or {}), accept)
        return body

    async def _conditional(self, url: str, accept: str) -> tuple[Any, str]:
        """GET ``url`` with its remembered ETag; its body and Link header, remembered if new."""
        cached = self._etags.get(url)
        response = await self._send("GET", url, accept=accept, etag=cached[0] if cached else None)
        if response.status_code == 304 and cached:
            self._etags.move_to_end(url)
            return cached[1], cached[2]
        body = response.json() if response.content else None
        link = response.headers.get("link", "")
        self._etags[url] = (response.headers.get("etag", ""), body, link)
        self._etags.move_to_end(url)
        while len(self._etags) > CACHE_SIZE:
            self._etags.popitem(last=False)
        return body, link

    async def paginate(
        self, path: str, params: dict[str, Any] | None = None, *, key: str | None = None
    ) -> list[Any]:
        """Every item of a REST list, following its pages.

        ``key`` names the list inside an answer that wraps it, such as ``workflow_runs``.
        """
        items: list[Any] = []
        url: str | None = self._with(path, {"per_page": PAGE_SIZE, **(params or {})})
        while url:
            body, link = await self._conditional(url, "application/vnd.github+json")
            items.extend(body[key] if key else body)
            match = _NEXT_LINK.search(link)
            url = match.group(1) if match else None
        return items

    async def text(self, path: str) -> str | None:
        """A file's raw contents through the contents API, or None when it is not there."""
        try:
            response = await self._send("GET", path, accept="application/vnd.github.raw+json")
        except NotFound:
            return None
        return response.text

    async def graphql(self, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        """A GraphQL query's ``data``; errors in the answer are raised, not returned.

        GitHub answers a field the token may not read with an error and a null, and a null in a
        field that cannot be null empties its parent too, so a partial answer is never safe to
        take as complete.
        """
        response = await self._send(
            "POST",
            "/graphql",
            accept="application/json",
            json={"query": query, "variables": variables or {}},
        )
        body = response.json()
        if body.get("errors"):
            messages = "; ".join(sorted({error.get("message", "?") for error in body["errors"]}))
            raise GitHubError(response.status_code, messages, "/graphql")
        return body["data"]


def _error(response: httpx2.Response, path: str) -> GitHubError:
    """The error a failed answer stands for."""
    try:
        message = response.json().get("message", "")
    except ValueError:
        # An error page (GitHub's own for a gateway timeout is HTML): its status says enough.
        message = response.reason_phrase
    status = response.status_code
    if status == 404:
        return NotFound(status, message, path)
    if status == 429 or (status == 403 and response.headers.get("x-ratelimit-remaining") == "0"):
        return RateLimited(status, message, path)
    if status == 403:
        return Forbidden(status, message, path)
    return GitHubError(status, message, path)


def _parse_expiry(value: str) -> datetime | None:
    """The token's expiry from GitHub's header, such as ``2027-01-31 12:00:00 UTC`` or with a
    numeric offset (``+0100``), or None when it reads as neither."""
    text = value.strip()
    if text.endswith(" UTC"):
        text = text.removesuffix(" UTC") + " +0000"
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S %z").astimezone(UTC)
    except ValueError:
        logger.warning("unreadable token expiration header: %r", value)
        return None
