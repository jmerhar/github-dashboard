"""GitHub's API as the tests script it, and builders for the answers it gives.

The real client runs against it through httpx's mock transport, so every request, header and
error goes through the same code as in production. A request no route answers raises, which
fails the test that made it.
"""

from __future__ import annotations

import json
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx2

Handler = Callable[[httpx2.Request], httpx2.Response]


def reply(status: int = 200, body: Any = None, headers: dict[str, str] | None = None) -> Handler:
    """A handler answering every request with ``status``, ``body`` as JSON, and ``headers``."""

    def handle(request: httpx2.Request) -> httpx2.Response:
        content = b"" if body is None else json.dumps(body).encode()
        return httpx2.Response(status, content=content, headers=headers or {})

    return handle


def reply_text(status: int, text: str) -> Handler:
    """A handler answering every request with ``status`` and a plain-text body."""

    def handle(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(status, text=text)

    return handle


@dataclass
class FakeGitHub:
    """Answers requests by method and path; GraphQL answers are taken from a queue in order."""

    URL = "https://api.github.test"

    routes: dict[tuple[str, str], Handler] = field(default_factory=dict)
    graphql: list[Handler] = field(default_factory=list)
    requests: list[httpx2.Request] = field(default_factory=list)
    #: What the search for recently closed Dependabot pull requests finds, answered apart from
    #: the queue: ``(repository, closedAt)`` pairs.
    closed_dependabot: list[tuple[str, str]] = field(default_factory=list)
    #: The search's nodes as they are, in place of ``closed_dependabot``, for odd answers.
    closed_nodes: list[Any] | None = None
    #: What the search for the owner's pull requests on others' repositories finds: nodes.
    external: list[Any] = field(default_factory=list)

    @property
    def transport(self) -> httpx2.MockTransport:
        return httpx2.MockTransport(self._handle)

    def on(self, method: str, path: str, handler: Handler) -> None:
        """Answer ``method path`` (the path without its query) with ``handler``."""
        self.routes[(method, path)] = handler

    def queue_graphql(self, *data: dict[str, Any]) -> None:
        """Answer the next GraphQL queries with ``data``, one each."""
        self.graphql.extend(reply(200, {"data": item}) for item in data)

    def _closed(self) -> dict[str, Any]:
        if self.closed_nodes is not None:
            return {"search": {"nodes": self.closed_nodes}}
        nodes = [
            {"closedAt": at, "repository": {"name": name, "owner": {"login": "octo"}}}
            for name, at in self.closed_dependabot
        ]
        return {"search": {"nodes": nodes}}

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if request.url.path == "/graphql" and request.method == "POST":
            query = json.loads(request.content)["query"]
            if "search(" in query and "reviewDecision" in query:
                return reply(200, {"data": {"search": {"nodes": self.external}}})(request)
            if "search(" in query:
                return reply(200, {"data": self._closed()})(request)
            if not self.graphql:
                raise AssertionError("an unexpected GraphQL query")
            return self.graphql.pop(0)(request)
        handler = self.routes.get((request.method, request.url.path))
        if handler is None:
            raise AssertionError(f"an unexpected request: {request.method} {request.url}")
        return handler(request)


def repo_node(name: str, database_id: int | None = None, **changes: Any) -> dict[str, Any]:
    """A repository node as the ``repos`` query returns it, green and with no pull requests."""
    node: dict[str, Any] = {
        "databaseId": database_id if database_id is not None else zlib.crc32(name.encode()),
        "name": name,
        "url": f"https://github.test/octo/{name}",
        "description": f"The {name} project",
        "isPrivate": False,
        "isFork": False,
        "isArchived": False,
        "createdAt": "2025-01-10T09:00:00Z",
        "pushedAt": "2026-11-20T12:00:00Z",
        "stargazerCount": 3,
        "issues": {"totalCount": 2},
        "primaryLanguage": {"name": "Python"},
        "parent": None,
        "latestRelease": {"tagName": "v1.2.0", "publishedAt": "2026-10-01T08:00:00Z"},
        "defaultBranchRef": {
            "name": "main",
            "target": {
                "oid": "a" * 40,
                "committedDate": "2026-11-20T11:59:00Z",
                "statusCheckRollup": {"state": "SUCCESS"},
            },
        },
        "pullRequests": {"nodes": []},
    }
    node.update(changes)
    return node


def pull_node(number: int, author: str = "dependabot", **changes: Any) -> dict[str, Any]:
    """An open pull request node, by Dependabot unless ``author`` says otherwise."""
    node: dict[str, Any] = {
        "number": number,
        "title": f"Bump something #{number}",
        "url": f"https://github.test/octo/x/pull/{number}",
        "isDraft": False,
        "createdAt": "2026-11-01T06:00:00Z",
        "updatedAt": "2026-11-02T06:00:00Z",
        "headRefOid": "b" * 40,
        "author": {
            "__typename": "Bot" if author.startswith("dependabot") else "User",
            "login": author,
        },
        "labels": {"nodes": [{"name": "dependencies"}]},
        "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "PENDING"}}}]},
    }
    node.update(changes)
    return node


def repos_page(nodes: list[dict[str, Any] | None], *, cursor: str | None = None) -> dict[str, Any]:
    """One page of the ``repos`` query; ``cursor`` set means another page follows."""
    return {
        "repositoryOwner": {
            "repositories": {
                "pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor},
                "nodes": nodes,
            }
        }
    }


def workflow_item(github_id: int, name: str = "CI", **changes: Any) -> dict[str, Any]:
    """A workflow as the REST API lists it."""
    item = {
        "id": github_id,
        "name": name,
        "path": f".github/workflows/{name.lower()}.yml",
        "state": "active",
        "created_at": "2025-06-01T10:00:00Z",
    }
    item.update(changes)
    return item


def run_item(github_id: int, workflow_id: int = 1, **changes: Any) -> dict[str, Any]:
    """A completed, successful workflow run as the REST API lists it: three minutes long."""
    item = {
        "id": github_id,
        "workflow_id": workflow_id,
        "name": "CI",
        "event": "push",
        "head_branch": "main",
        "head_sha": "c" * 40,
        "status": "completed",
        "conclusion": "success",
        "run_attempt": 1,
        "html_url": f"https://github.test/octo/app/actions/runs/{github_id}",
        "created_at": "2026-12-06T10:00:00Z",
        "run_started_at": "2026-12-06T10:00:10Z",
        "updated_at": "2026-12-06T10:03:10Z",
    }
    item.update(changes)
    return item


def job_item(name: str = "test", labels: list[str] | None = None, **changes: Any) -> dict[str, Any]:
    """A job of a run: queued ten seconds, ran two minutes."""
    item = {
        "name": name,
        "conclusion": "success",
        "labels": labels if labels is not None else ["ubuntu-latest"],
        "created_at": "2026-12-06T10:00:10Z",
        "started_at": "2026-12-06T10:00:20Z",
        "completed_at": "2026-12-06T10:02:20Z",
    }
    item.update(changes)
    return item


def external_node(repo: str, number: int, **changes: Any) -> dict[str, Any]:
    """The owner's open pull request on someone else's repository, awaiting review, green."""
    node: dict[str, Any] = {
        "number": number,
        "title": f"Fix something in {repo}",
        "url": f"https://github.test/{repo}/pull/{number}",
        "isDraft": False,
        "createdAt": "2026-11-20T10:00:00Z",
        "updatedAt": "2026-12-01T10:00:00Z",
        "reviewDecision": "REVIEW_REQUIRED",
        "repository": {"nameWithOwner": repo},
        "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "SUCCESS"}}}]},
    }
    node.update(changes)
    return node
