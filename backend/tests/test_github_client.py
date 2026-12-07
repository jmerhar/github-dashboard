"""The GitHub client: conditional reads, pages, errors and what it learns about the token."""

from datetime import UTC, datetime

import httpx2
import pytest
from fakes import FakeGitHub, reply, reply_text

from github_dashboard.github.client import (
    Forbidden,
    GitHub,
    GitHubError,
    NotFound,
    RateLimited,
)


@pytest.fixture
async def client(github: FakeGitHub):
    async with httpx2.AsyncClient(transport=github.transport) as http:
        yield GitHub(http, "secret", api_url=FakeGitHub.URL + "/")


async def test_a_read_is_authenticated_and_versioned(client: GitHub, github: FakeGitHub) -> None:
    github.on("GET", "/repos/octo/a", reply(200, {"name": "a"}))

    assert await client.get("/repos/octo/a") == {"name": "a"}
    sent = github.requests[0]
    assert sent.headers["authorization"] == "Bearer secret"
    assert sent.headers["x-github-api-version"] == "2022-11-28"
    assert "if-none-match" not in sent.headers


async def test_an_unchanged_resource_comes_from_the_remembered_answer(
    client: GitHub, github: FakeGitHub
) -> None:
    answers = iter([reply(200, {"n": 1}, {"etag": '"v1"'}), reply(304)])
    github.on("GET", "/r", lambda request: next(answers)(request))

    assert await client.get("/r") == {"n": 1}
    assert await client.get("/r") == {"n": 1}
    assert github.requests[1].headers["if-none-match"] == '"v1"'


async def test_an_answer_without_an_etag_is_fetched_whole_again(
    client: GitHub, github: FakeGitHub
) -> None:
    github.on("GET", "/r", reply(200, {"n": 1}))

    await client.get("/r")
    await client.get("/r")

    assert "if-none-match" not in github.requests[1].headers


async def test_parameters_join_a_query_the_path_already_has(
    client: GitHub, github: FakeGitHub
) -> None:
    github.on("GET", "/r", reply(200, []))

    await client.get("/r?a=1", {"b": 2})

    assert dict(github.requests[0].url.params) == {"a": "1", "b": "2"}


async def test_a_list_is_followed_through_its_pages(client: GitHub, github: FakeGitHub) -> None:
    def pages(request: httpx2.Request) -> httpx2.Response:
        if request.url.params.get("page") == "2":
            return reply(200, {"items": [3]})(request)
        link = f'<{FakeGitHub.URL}/runs?per_page=100&page=2>; rel="next", <x>; rel="last"'
        return reply(200, {"items": [1, 2]}, {"link": link})(request)

    github.on("GET", "/runs", pages)

    assert await client.paginate("/runs", {"status": "done"}, key="items") == [1, 2, 3]
    assert github.requests[0].url.params["per_page"] == "100"
    assert github.requests[0].url.params["status"] == "done"


async def test_a_bare_list_needs_no_key(client: GitHub, github: FakeGitHub) -> None:
    github.on("GET", "/tags", reply(200, ["v1"]))

    assert await client.paginate("/tags") == ["v1"]


async def test_the_rate_limit_and_the_token_expiry_are_kept(
    client: GitHub, github: FakeGitHub
) -> None:
    headers = {
        "x-ratelimit-limit": "5000",
        "x-ratelimit-remaining": "4990",
        "x-ratelimit-reset": "1796000000",
        "x-ratelimit-resource": "core",
        "github-authentication-token-expiration": "2027-03-01 10:00:00 UTC",
    }
    github.on("GET", "/r", reply(200, {}, headers))

    await client.get("/r")

    assert client.rate["core"].remaining == 4990
    assert client.rate["core"].reset == datetime.fromtimestamp(1796000000, UTC)
    assert client.token_expires_at == datetime(2027, 3, 1, 10, tzinfo=UTC)


async def test_an_unreadable_expiry_is_ignored(client: GitHub, github: FakeGitHub, caplog) -> None:
    github.on("GET", "/r", reply(200, {}, {"github-authentication-token-expiration": "soon"}))

    await client.get("/r")

    assert client.token_expires_at is None
    assert "unreadable token expiration" in caplog.text


@pytest.mark.parametrize(
    ("status", "headers", "error"),
    [
        (404, {}, NotFound),
        (403, {}, Forbidden),
        (403, {"x-ratelimit-remaining": "0"}, RateLimited),
        (429, {}, RateLimited),
        (502, {}, GitHubError),
    ],
)
async def test_a_refusal_is_raised_as_its_kind(
    client: GitHub, github: FakeGitHub, status: int, headers: dict, error: type
) -> None:
    github.on("GET", "/r", reply(status, {"message": "nope"}, headers))

    with pytest.raises(error) as raised:
        await client.get("/r")

    assert (raised.value.status, raised.value.message) == (status, "nope")
    assert str(raised.value) == f"/r: {status} nope"


async def test_a_refusal_that_is_not_json_is_named_by_its_status(
    client: GitHub, github: FakeGitHub
) -> None:
    github.on("GET", "/r", reply_text(504, "<!DOCTYPE html><html>a long page</html>"))

    with pytest.raises(GitHubError) as raised:
        await client.get("/r")

    assert str(raised.value) == "/r: 504 Gateway Timeout"


async def test_a_file_is_read_raw_or_found_missing(client: GitHub, github: FakeGitHub) -> None:
    github.on("GET", "/repos/octo/a/contents/x.toml", reply_text(200, "k=1"))
    github.on("GET", "/repos/octo/a/contents/y.toml", reply(404, {"message": "Not Found"}))

    assert await client.text("/repos/octo/a/contents/x.toml") == "k=1"
    assert github.requests[0].headers["accept"] == "application/vnd.github.raw+json"
    assert await client.text("/repos/octo/a/contents/y.toml") is None


async def test_graphql_returns_data_and_raises_errors(client: GitHub, github: FakeGitHub) -> None:
    github.queue_graphql({"viewer": {"login": "octo"}})
    github.graphql.append(
        reply(200, {"data": None, "errors": [{"message": "b"}, {"message": "a"}, {"message": "a"}]})
    )

    assert await client.graphql("{ viewer { login } }") == {"viewer": {"login": "octo"}}
    with pytest.raises(GitHubError, match="a; b"):
        await client.graphql("{ broken }", {"x": 1})
