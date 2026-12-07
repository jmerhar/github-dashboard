"""``python -m github_dashboard probe``: what the tokens can read."""

from fakes import FakeGitHub, reply, repo_node, repos_page

from github_dashboard.github.probe import checks, run_probe


def answer_all(github: FakeGitHub, repo: str, **special) -> None:
    """Answer every check against ``repo`` with 200, except those in ``special`` by label."""
    for check in checks("octo", repo):
        path = check.path.split("?")[0]
        github.on("GET", path, special.get(check.label, reply(200, [])))


async def test_every_check_passing_exits_zero(settings, github: FakeGitHub, capsys) -> None:
    settings.github_packages_token = "packages"
    answer_all(github, "named")
    github.on("GET", "/users/octo/packages", reply(200, [{"name": "img"}]))

    assert await run_probe(settings, "named", github.transport) == 0

    out = capsys.readouterr().out
    assert "Checking octo/named" in out
    assert "container packages   ok       1 visible" in out
    packages = [r for r in github.requests if r.url.path == "/users/octo/packages"][0]
    assert packages.headers["authorization"] == "Bearer packages"
    assert packages.url.params["package_type"] == "container"


async def test_off_denied_and_failing_are_told_apart(settings, github: FakeGitHub, capsys) -> None:
    github.queue_graphql(repos_page([repo_node("latest")]))
    answer_all(
        github,
        "latest",
        **{
            "code scanning": reply(404, {"message": "no analysis found"}),
            "billing": reply(403, {"message": "Resource not accessible"}),
            "caches": reply(500, {"message": "boom"}),
        },
    )
    github.on(
        "GET",
        "/repos/octo/latest",
        reply(200, {}, {"github-authentication-token-expiration": "2027-01-02 00:00:00 UTC"}),
    )

    assert await run_probe(settings, None, github.transport) == 1

    out = capsys.readouterr().out
    assert "Checking octo/latest" in out
    assert "code scanning        off      no analysis found" in out
    assert "billing              denied   needs Plan (account): Resource not accessible" in out
    assert "caches               error" in out
    assert "container packages   not set" in out
    assert "The token expires on 2027-01-02." in out


async def test_a_packages_token_without_the_scope_is_denied(settings, github, capsys) -> None:
    settings.github_packages_token = "weak"
    answer_all(github, "r")
    github.on("GET", "/users/octo/packages", reply(403, {"message": "Forbidden"}))

    assert await run_probe(settings, "r", github.transport) == 1
    assert "needs read:packages: Forbidden" in capsys.readouterr().out


async def test_nothing_configured_is_said_so(settings, capsys) -> None:
    settings.github_token = None

    assert await run_probe(settings, None) == 1
    assert "GITHUB_OWNER and GITHUB_TOKEN" in capsys.readouterr().out
