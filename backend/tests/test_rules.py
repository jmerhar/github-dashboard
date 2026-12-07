"""The rules, each on hand-built repositories: what raises a finding and what does not."""

from datetime import UTC, datetime, timedelta

import pytest

from github_dashboard import features
from github_dashboard.github.client import RateLimit
from github_dashboard.models import PullRequest, Repo, SyncState
from github_dashboard.rules import Context, all_rules, ci, collector, dependabot, pulls, repos

NOW = datetime(2026, 12, 7, 12, tzinfo=UTC)


def ago(**span) -> datetime:
    return NOW - timedelta(**span)


def repo(name: str = "app", *prs: PullRequest, **fields) -> Repo:
    values = {
        "name": name,
        "url": f"https://github.test/octo/{name}",
        "archived": False,
        "fork": False,
        "private": False,
        "default_branch": "main",
        "head_sha": "abcdef1234",
        "ci_state": "SUCCESS",
        "created_at": ago(days=800),
        "pushed_at": ago(days=1),
        "dependabot_closed_at": None,
    }
    values.update(fields)
    made = Repo(**values)
    made.pull_requests = list(prs)
    return made


def pr(number: int = 1, author: str = "dependabot", **fields) -> PullRequest:
    values = {
        "number": number,
        "title": f"Bump x #{number}",
        "url": f"https://github.test/octo/app/pull/{number}",
        "author": author,
        "author_is_bot": author.startswith("dependabot") or author.endswith("[bot]"),
        "draft": False,
        "labels": [],
        "check_state": "SUCCESS",
        "created_at": ago(days=1),
        "updated_at": ago(days=1),
    }
    values.update(fields)
    return PullRequest(**values)


def ctx(*items: Repo, **fields) -> Context:
    values = {
        "now": NOW,
        "owner": "octo",
        "repos": list(items),
        "jobs": {},
        "needed_jobs": {"repos", "findings", "digest", "snapshot"},
        "rate": {},
        "token_expires_at": None,
    }
    values.update(fields)
    return Context(**values)


def params(key: str, **changes) -> dict:
    return {**features.BY_KEY[key].params, **changes}


def keys(found) -> list[str]:
    return sorted(item.key for item in found)


def test_every_rule_has_a_feature_and_every_rule_feature_a_rule() -> None:
    rule_features = {f.key for f in features.FEATURES if f.kind == "rule"}
    assert set(all_rules()) == rule_features


class TestCiFailing:
    def test_a_failing_or_erroring_default_branch_is_urgent(self) -> None:
        found = ci.failing(
            ctx(repo("red", ci_state="FAILURE"), repo("err", ci_state="ERROR"), repo("ok")), {}
        )
        assert keys(found) == ["ci_failing:err", "ci_failing:red"]
        red = next(item for item in found if item.repo == "red")
        assert (red.severity, red.title) == ("urgent", "CI is failing on main")
        assert red.detail == "The checks on main (abcdef1) failed."
        assert red.url == "https://github.test/octo/red/commits/main"

    def test_pending_unchecked_and_archived_repositories_are_left_alone(self) -> None:
        items = [
            repo("p", ci_state="PENDING"),
            repo("n", ci_state=None),
            repo("a", ci_state="FAILURE", archived=True),
        ]
        assert ci.failing(ctx(*items), {}) == []


class TestCollector:
    P = params("rule.collector")

    def job(self, name="repos", **fields) -> dict:
        values = {"job": name, "failures": 0, "last_success_at": ago(minutes=5)}
        values.update(fields)
        return {name: SyncState(**values)}

    def test_a_job_failing_for_an_hour_since_its_first_failure_is_urgent(self) -> None:
        jobs = self.job(failures=4, failing_since=ago(minutes=61), last_error="boom")
        found = collector.health(ctx(jobs=jobs), self.P)
        assert keys(found) == ["collector:job:repos"]
        assert found[0].detail == "4 failures in a row; the last: boom"

    def test_a_job_that_never_succeeded_counts_from_its_first_failure(self) -> None:
        never = self.job(failures=3, last_success_at=None, failing_since=ago(minutes=90))
        assert keys(collector.health(ctx(jobs=never), self.P)) == ["collector:job:repos"]
        unstamped = self.job(failures=1, failing_since=None, last_error_at=ago(minutes=60))
        assert keys(collector.health(ctx(jobs=unstamped), self.P)) == ["collector:job:repos"]
        blank = self.job(failures=1, failing_since=None, last_error_at=None)
        assert keys(collector.health(ctx(jobs=blank), self.P)) == ["collector:job:repos"]

    def test_one_failure_of_an_hourly_job_is_not_enough(self) -> None:
        jobs = self.job(
            "workflows", failures=1, last_success_at=ago(minutes=61), failing_since=ago(minutes=1)
        )
        assert collector.health(ctx(jobs=jobs, needed_jobs={"workflows"}), self.P) == []

    def test_the_threshold_counts_from_its_exact_minute(self) -> None:
        at = self.job(failures=1, failing_since=ago(minutes=60))
        before = self.job(failures=1, failing_since=ago(minutes=59))
        assert keys(collector.health(ctx(jobs=at), self.P)) == ["collector:job:repos"]
        assert collector.health(ctx(jobs=before), self.P) == []

    @pytest.mark.parametrize(
        "jobs",
        [
            {"repos": SyncState(job="repos", failures=2, failing_since=ago(minutes=30))},
            {"repos": SyncState(job="repos", failures=0, last_success_at=ago(days=3))},
            {"snapshot": SyncState(job="snapshot", failures=9, failing_since=ago(days=3))},
            {"other": SyncState(job="other", failures=9, failing_since=ago(days=3))},
        ],
    )
    def test_recent_healthy_unwatched_and_unneeded_jobs_are_left_alone(self, jobs) -> None:
        assert collector.health(ctx(jobs=jobs), self.P) == []

    def test_a_spent_rate_limit_is_urgent_until_it_resets(self) -> None:
        spent = {"core": RateLimit(5000, 0, NOW + timedelta(minutes=10))}
        found = collector.health(ctx(rate=spent), self.P)
        assert keys(found) == ["collector:rate:core"]
        reset = {"core": RateLimit(5000, 0, NOW - timedelta(minutes=1))}
        left = {"core": RateLimit(5000, 1, NOW + timedelta(minutes=10))}
        assert collector.health(ctx(rate=reset), self.P) == []
        assert collector.health(ctx(rate=left), self.P) == []

    def test_a_token_expiring_within_the_threshold_is_urgent(self) -> None:
        soon = collector.health(ctx(token_expires_at=NOW + timedelta(days=14)), self.P)
        assert keys(soon) == ["collector:token"]
        assert "2026-12-21" in soon[0].detail
        assert collector.health(ctx(token_expires_at=NOW + timedelta(days=15)), self.P) == []


class TestDependabotPause:
    P = params("rule.dependabot_pause")

    def test_the_quiet_time_counts_from_the_later_of_oldest_open_and_last_closed(self) -> None:
        old = pr(1, created_at=ago(days=50))
        never_closed = repo("a", old)
        closed_lately = repo("b", pr(2, created_at=ago(days=50)), dependabot_closed_at=ago(days=10))
        closed_long_ago = repo(
            "c", pr(3, created_at=ago(days=40)), dependabot_closed_at=ago(days=60)
        )
        found = dependabot.pause(ctx(never_closed, closed_lately, closed_long_ago), self.P)
        assert keys(found) == ["dependabot_pause:a", "dependabot_pause:c"]
        a = next(item for item in found if item.repo == "a")
        assert (a.severity, a.title) == ("warn", "Dependabot pauses version updates in 40 days")
        assert a.url == "https://github.test/octo/a/pulls/app%2Fdependabot"

    def test_it_is_urgent_from_the_urgent_threshold_and_says_when_paused(self) -> None:
        close = repo("close", pr(created_at=ago(days=75)))
        paused = repo("paused", pr(created_at=ago(days=120)))
        found = {item.repo: item for item in dependabot.pause(ctx(close, paused), self.P)}
        assert found["close"].severity == "urgent"
        assert found["close"].title == "Dependabot pauses version updates in 15 days"
        assert found["paused"].title == "Dependabot's version updates are paused"

    def test_other_authors_archived_repositories_and_forks_are_left_alone(self) -> None:
        mine = repo("mine", pr(author="octo", created_at=ago(days=200)))
        archived = repo("arch", pr(created_at=ago(days=200)), archived=True)
        fork = repo("fork", pr(created_at=ago(days=200)), fork=True)
        assert dependabot.pause(ctx(mine, archived, fork), self.P) == []
        with_forks = dependabot.pause(ctx(fork), params("rule.dependabot_pause", forks=True))
        assert keys(with_forks) == ["dependabot_pause:fork"]


class TestDependabotStuck:
    P = params("rule.dependabot_stuck")

    def test_each_reason_to_leave_a_pull_request_is_a_warning(self) -> None:
        item = repo(
            "app",
            pr(1, labels=["hold"]),
            pr(2, title="Bump the npm-majors group across 1 directory with 2 updates"),
            pr(3, check_state="FAILURE"),
            pr(4, check_state="PENDING", created_at=ago(days=3)),
            pr(5, check_state=None),
            pr(6, check_state="SUCCESS"),
            pr(7, check_state="PENDING", created_at=ago(hours=5)),
            pr(8, title="Bump the npm-majors-auto group with 1 update"),
        )
        found = {item.key: item for item in dependabot.stuck(ctx(item), self.P)}
        assert sorted(found) == [f"dependabot_stuck:app#{n}" for n in (1, 2, 3, 4, 5)]
        assert found["dependabot_stuck:app#1"].title == "#1 is held by its hold label"
        assert found["dependabot_stuck:app#5"].title == "#5 has no checks, so it is never merged"
        assert found["dependabot_stuck:app#3"].url == "https://github.test/octo/app/pull/3"

    def test_repositories_where_no_checks_are_expected_merge_without_them(self) -> None:
        item = repo("deploy-only", pr(1, check_state=None))
        P = params("rule.dependabot_stuck", no_checks_repos=" other, deploy-only ,")
        assert dependabot.stuck(ctx(item), P) == []

    def test_archived_repositories_and_forks_are_left_alone(self) -> None:
        items = [
            repo("a", pr(check_state=None), archived=True),
            repo("f", pr(check_state=None), fork=True),
        ]
        assert dependabot.stuck(ctx(*items), self.P) == []

    @pytest.mark.parametrize(
        ("state", "labels", "title", "expected"),
        [
            ("SUCCESS", [], "Bump x", "merge"),
            ("EXPECTED", [], "Bump x", "pending"),
            ("ERROR", [], "Bump x", "failing"),
            ("SUCCESS", ["hold", "x"], "Bump the a-majors group", "held"),
            ("FAILURE", [], "Bump the py-majors group", "majors"),
        ],
    )
    def test_the_verdict_matches_the_merge_job(self, state, labels, title, expected) -> None:
        pull = pr(check_state=state, labels=labels, title=title)
        assert dependabot.verdict(pull, set(), "app") == expected


class TestPullRequests:
    P = params("rule.pull_requests")

    def test_someone_elses_and_the_owners_old_ones_wait(self) -> None:
        item = repo(
            "app",
            pr(1, author="stranger"),
            pr(2, author="Octo", created_at=ago(days=14)),
            pr(3, author="octo", created_at=ago(days=13)),
            pr(4, author="stranger", draft=True),
            pr(5, author="renovate[bot]"),
            pr(6, author="dependabot"),
        )
        item.pull_requests[0].author = None
        found = {item.key: item for item in pulls.waiting(ctx(item), self.P)}
        assert sorted(found) == ["pr_own:app#2", "pr_review:app#1"]
        assert found["pr_review:app#1"].title == "#1 from a deleted account waits for review"
        assert found["pr_own:app#2"].title == "Your #2 has been open 14 days"

    def test_archived_repositories_are_left_alone(self) -> None:
        item = repo("a", pr(author="stranger"), archived=True)
        assert pulls.waiting(ctx(item), self.P) == []

    def test_a_named_reviewer_is_named(self) -> None:
        found = pulls.waiting(ctx(repo("a", pr(author="stranger"))), self.P)
        assert found[0].title == "#1 from stranger waits for review"


class TestIdleRepos:
    P = params("rule.idle_repos")

    def test_a_repository_unpushed_for_a_year_is_noted(self) -> None:
        found = repos.idle(
            ctx(
                repo("year", pushed_at=ago(days=400)),
                repo("ancient", pushed_at=ago(days=2000)),
                repo("never", pushed_at=None, created_at=ago(days=366)),
                repo("fresh"),
                repo("archived", pushed_at=ago(days=999), archived=True),
            ),
            self.P,
        )
        titles = {item.repo: (item.severity, item.title) for item in found}
        assert titles == {
            "year": ("info", "No push for 400 days"),
            "ancient": ("info", "No push for 5 years"),
            "never": ("info", "No push for 366 days"),
        }
