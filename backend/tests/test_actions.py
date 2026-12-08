"""GitHub Actions: the workflows and runs jobs, the CI rules, and the CI page."""

from datetime import UTC, datetime, timedelta

import pytest
from fakes import (
    FakeGitHub,
    job_item,
    reply,
    reply_text,
    repo_node,
    repos_page,
    run_item,
    workflow_item,
)
from sqlalchemy import select

from github_dashboard import features
from github_dashboard.collect import actions
from github_dashboard.models import Repo, Workflow, WorkflowJob, WorkflowRun
from github_dashboard.rules import Context
from github_dashboard.rules import actions as rules

WORKFLOW_FILE = 'name: Nightly\non:\n  schedule:\n    - cron: "17 6 * * *"\n  push:\n'


async def with_repo(app, github: FakeGitHub, name: str = "app", **changes) -> None:
    github.queue_graphql(repos_page([repo_node(name, **changes)]))
    assert await app.state.services.collector.run("repos")


async def stored(app, model) -> list:
    async with app.state.services.sessionmaker() as db:
        return list((await db.execute(select(model))).scalars())


class TestCrons:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            (WORKFLOW_FILE, ["17 6 * * *"]),
            (
                '"on":\n  schedule:\n    - cron: "0 0 * * 1"\n    - {}\n    - cron: ""\n',
                ["0 0 * * 1"],
            ),
            ("on: push\n", []),
            ("on:\n  push:\n", []),
            ("- a list\n", []),
            ("on: [\n", []),
            (None, []),
        ],
    )
    def test_the_schedule_is_read_from_the_file(self, text, expected) -> None:
        assert actions.crons(text) == expected

    @pytest.mark.parametrize(
        ("labels", "kind"),
        [
            (["ubuntu-latest"], "linux"),
            (["ubuntu-24.04-arm"], "linux-arm"),
            (["macos-15"], "macos"),
            (["windows-latest"], "windows"),
            (["self-hosted", "linux"], "self-hosted"),
            ([], "linux"),
        ],
    )
    def test_the_runner_kind_comes_from_the_labels(self, labels, kind) -> None:
        assert actions.runner(labels) == kind


class TestWorkflowsJob:
    async def test_workflows_and_their_schedules_are_stored(self, app, github: FakeGitHub) -> None:
        await with_repo(app, github)
        github.on(
            "GET",
            "/repos/octo/app/actions/workflows",
            reply(
                200,
                {
                    "workflows": [
                        workflow_item(1, "Nightly"),
                        workflow_item(
                            2, "Dependabot", path="dynamic/dependabot/dependabot-updates"
                        ),
                    ]
                },
            ),
        )
        github.on(
            "GET",
            "/repos/octo/app/contents/.github/workflows/nightly.yml",
            reply_text(200, WORKFLOW_FILE),
        )

        assert await app.state.services.collector.run("workflows")

        flows = {flow.github_id: flow for flow in await stored(app, Workflow)}
        assert (flows[1].name, flows[1].crons, flows[1].state) == (
            "Nightly",
            ["17 6 * * *"],
            "active",
        )
        assert flows[2].crons == []

        github.on(
            "GET",
            "/repos/octo/app/actions/workflows",
            reply(200, {"workflows": [workflow_item(1, "Nightly", state="disabled_inactivity")]}),
        )
        await app.state.services.collector.run("workflows")
        flows = await stored(app, Workflow)
        assert [(f.github_id, f.state) for f in flows] == [(1, "disabled_inactivity")]

    async def test_archived_repositories_are_skipped(self, app, github: FakeGitHub) -> None:
        await with_repo(app, github, isArchived=True)
        assert await app.state.services.collector.run("workflows")
        assert await stored(app, Workflow) == []


class TestRunsJob:
    async def test_runs_and_their_jobs_are_stored(self, app, github: FakeGitHub) -> None:
        await with_repo(app, github)
        github.on(
            "GET",
            "/repos/octo/app/actions/runs",
            reply(
                200,
                {
                    "workflow_runs": [
                        run_item(10),
                        run_item(
                            11,
                            status="in_progress",
                            conclusion=None,
                            updated_at="2026-12-06T10:01:00Z",
                        ),
                    ]
                },
            ),
        )
        github.on(
            "GET",
            "/repos/octo/app/actions/runs/10/jobs",
            reply(
                200,
                {
                    "jobs": [
                        job_item("test"),
                        job_item("mac", ["macos-15"], started_at=None),
                    ]
                },
            ),
        )

        assert await app.state.services.collector.run("runs")

        runs = {run.github_id: run for run in await stored(app, WorkflowRun)}
        assert (runs[10].duration, runs[10].jobs_read) == (180, True)
        assert (runs[11].duration, runs[11].jobs_read) == (None, False)
        jobs = {job.name: job for job in await stored(app, WorkflowJob)}
        assert (jobs["test"].runner, jobs["test"].queued, jobs["test"].duration) == (
            "linux",
            10,
            120,
        )
        assert (jobs["mac"].runner, jobs["mac"].queued, jobs["mac"].duration) == (
            "macos",
            None,
            None,
        )
        first = [r for r in github.requests if r.url.path == "/repos/octo/app/actions/runs"][0]
        assert first.url.params["created"].startswith(">=")

    async def test_a_later_read_starts_before_the_newest_run_and_rereads_reruns(
        self, app, github: FakeGitHub
    ) -> None:
        await with_repo(app, github)
        github.on(
            "GET", "/repos/octo/app/actions/runs", reply(200, {"workflow_runs": [run_item(10)]})
        )
        github.on("GET", "/repos/octo/app/actions/runs/10/jobs", reply(200, {"jobs": [job_item()]}))
        collector = app.state.services.collector
        await collector.run("runs")

        github.on(
            "GET",
            "/repos/octo/app/actions/runs",
            reply(200, {"workflow_runs": [run_item(10, run_attempt=2)]}),
        )
        await collector.run("runs")

        reads = [r for r in github.requests if r.url.path == "/repos/octo/app/actions/runs"]
        assert reads[-1].url.params["created"] == ">=2026-12-04"
        jobs_reads = [r for r in github.requests if r.url.path.endswith("/jobs")]
        assert len(jobs_reads) == 2
        assert len(await stored(app, WorkflowJob)) == 1

    async def test_runs_older_than_half_a_year_are_dropped(self, app, github: FakeGitHub) -> None:
        await with_repo(app, github)
        github.on(
            "GET",
            "/repos/octo/app/actions/runs",
            reply(
                200,
                {
                    "workflow_runs": [
                        run_item(
                            1,
                            created_at="2025-01-01T00:00:00Z",
                            status="queued",
                            run_started_at=None,
                        ),
                    ]
                },
            ),
        )
        assert await app.state.services.collector.run("runs")
        assert await stored(app, WorkflowRun) == []


NOW = datetime(2026, 12, 7, 12, tzinfo=UTC)


def make_repo(name="app", **fields) -> Repo:
    values = {
        "id": 1,
        "name": name,
        "url": f"https://github.test/octo/{name}",
        "archived": False,
        "fork": False,
    }
    values.update(fields)
    return Repo(**values)


def flow(
    repo: Repo, github_id=1, crons=None, state="active", created=NOW - timedelta(days=200)
) -> Workflow:
    made = Workflow(
        github_id=github_id,
        name="Nightly",
        path=".github/workflows/nightly.yml",
        state=state,
        crons=crons or [],
        created_at=created,
    )
    made.repo = repo
    return made


def run(
    created: datetime,
    *,
    workflow=1,
    event="push",
    conclusion="success",
    duration=120,
    attempt=1,
    repo_id=1,
) -> WorkflowRun:
    return WorkflowRun(
        repo_id=repo_id,
        workflow_github_id=workflow,
        name="CI",
        event=event,
        status="completed",
        conclusion=conclusion,
        duration=duration,
        attempt=attempt,
        created_at=created,
    )


def ctx(repos=(), workflows=(), runs=()) -> Context:
    return Context(
        now=NOW,
        owner="octo",
        repos=list(repos),
        jobs={},
        needed_jobs=set(),
        rate={},
        token_expires_at=None,
        workflows=list(workflows),
        runs=list(runs),
    )


def params(key, **changes):
    return {**features.BY_KEY[key].params, **changes}


class TestDisabled:
    P = params("rule.workflow_disabled")

    def test_disabled_for_inactivity_is_urgent_and_by_hand_a_warning(self) -> None:
        repo = make_repo()
        found = rules.disabled(
            ctx(
                workflows=[
                    flow(repo, 1, state="disabled_inactivity"),
                    flow(repo, 2, state="disabled_manually"),
                    flow(repo, 3),
                ]
            ),
            self.P,
        )
        assert [(f.key, f.severity) for f in found] == [
            ("workflow_disabled:app:1", "urgent"),
            ("workflow_disabled:app:2", "warn"),
        ]
        assert found[0].title == "GitHub disabled Nightly for inactivity"
        assert found[0].url == "https://github.test/octo/app/actions/workflows/nightly.yml"

    def test_archived_repositories_and_forks_are_left_alone_unless_asked(self) -> None:
        archived, fork = make_repo(archived=True), make_repo("f", fork=True)
        items = [
            flow(archived, state="disabled_manually"),
            flow(fork, 2, state="disabled_manually"),
        ]
        assert rules.disabled(ctx(workflows=items), self.P) == []
        assert (
            len(rules.disabled(ctx(workflows=items), params("rule.workflow_disabled", forks=True)))
            == 1
        )


class TestOverdue:
    P = params("rule.schedule_overdue")

    def test_a_schedule_that_missed_its_last_two_fires_is_urgent(self) -> None:
        repo = make_repo()
        daily = flow(repo, crons=["0 6 * * *"])
        ran = [run(datetime(2026, 12, 5, 6, 5, tzinfo=UTC), event="schedule")]
        found = rules.overdue(ctx(workflows=[daily], runs=ran), self.P)
        assert [f.key for f in found] == ["schedule_overdue:app:1"]
        assert found[0].title == "Nightly has not run on schedule since 2026-12-05"
        assert found[0].detail == "It should run on 0 6 * * * (UTC)."

    def test_a_run_since_it_was_last_due_or_a_late_first_fire_is_fine(self) -> None:
        repo = make_repo()
        daily = flow(repo, crons=["0 6 * * *"])
        on_time = [run(datetime(2026, 12, 7, 6, 40, tzinfo=UTC), event="schedule")]
        assert rules.overdue(ctx(workflows=[daily], runs=on_time), self.P) == []
        pushes = [run(datetime(2026, 12, 7, 6, 40, tzinfo=UTC), event="push")]
        never = rules.overdue(ctx(workflows=[daily], runs=pushes), self.P)
        assert never[0].title == "Nightly has not run on its schedule"

    def test_new_inactive_unscheduled_far_and_broken_schedules_are_not_judged(self) -> None:
        repo = make_repo()
        items = [
            flow(repo, 1, crons=["0 6 * * *"], created=NOW - timedelta(hours=5)),
            flow(repo, 2, crons=["0 6 * * *"], state="disabled_manually"),
            flow(repo, 3),
            flow(repo, 4, crons=["0 0 1 1 *"]),
            flow(repo, 5, crons=["not a cron"]),
            flow(make_repo("fork", fork=True), 6, crons=["0 6 * * *"]),
        ]
        assert rules.overdue(ctx(workflows=items), self.P) == []

    def test_a_frequent_schedule_is_judged_its_grace_back(self) -> None:
        hourly = params("rule.schedule_overdue", grace_hours=1)
        every_five = flow(make_repo(), crons=["*/5 * * * *"])
        recent = [run(NOW - timedelta(minutes=9), event="schedule")]
        assert rules.overdue(ctx(workflows=[every_five], runs=recent), hourly) == []
        stopped = [run(NOW - timedelta(minutes=70), event="schedule")]
        assert len(rules.overdue(ctx(workflows=[every_five], runs=stopped), hourly)) == 1

    def test_a_daily_run_github_started_hours_late_is_not_overdue(self) -> None:
        # Due at 06:17 each day; yesterday's started at 15:38 and today's has not yet.
        daily = flow(make_repo(), crons=["17 6 * * *"])
        late = [run(datetime(2026, 12, 6, 15, 38, tzinfo=UTC), event="schedule")]
        assert rules.overdue(ctx(workflows=[daily], runs=late), self.P) == []
        two_days = [run(datetime(2026, 12, 5, 15, 38, tzinfo=UTC), event="schedule")]
        assert len(rules.overdue(ctx(workflows=[daily], runs=two_days), self.P)) == 1

    def test_a_run_exactly_when_due_counts(self) -> None:
        daily = flow(make_repo(), crons=["0 6 * * *"])
        exactly = [run(datetime(2026, 12, 7, 6, tzinfo=UTC), event="schedule")]
        assert rules.overdue(ctx(workflows=[daily], runs=exactly), self.P) == []

    def test_the_latest_scheduled_run_counts(self) -> None:
        repo = make_repo()
        daily = flow(repo, crons=["0 6 * * *"])
        ran = [
            run(datetime(2026, 12, 7, 7, tzinfo=UTC), event="schedule"),
            run(datetime(2026, 11, 1, tzinfo=UTC), event="schedule"),
        ]
        assert rules.overdue(ctx(workflows=[daily], runs=ran), self.P) == []


class TestWorkflowFailing:
    P = params("rule.workflow_failing")

    def runs(self, *conclusions: str, event="schedule", branch=None) -> list[WorkflowRun]:
        """Runs a day apart, the newest first."""
        made = []
        for n, conclusion in enumerate(conclusions):
            item = run(NOW - timedelta(days=n), event=event, conclusion=conclusion)
            item.url = f"https://github.test/octo/app/actions/runs/{n}"
            item.branch = branch
            made.append(item)
        return made

    def test_one_failure_warns_and_two_in_a_row_are_urgent(self) -> None:
        daily = flow(make_repo(), crons=["17 6 * * *"])
        found = rules.workflow_failing(
            ctx(workflows=[daily], runs=self.runs("failure", "success")), self.P
        )
        [once] = found
        assert (once.key, once.rule, once.severity, once.title) == (
            "workflow_failing:app:1",
            "rule.workflow_failing",
            "warn",
            "Nightly failed its last run",
        )
        assert once.url == "https://github.test/octo/app/actions/runs/0"
        assert once.detail == (
            f"Failing since {NOW:%Y-%m-%d %H:%M} UTC; the latest run on schedule."
        )
        two = rules.workflow_failing(
            ctx(workflows=[daily], runs=self.runs("failure", "failure")), self.P
        )
        assert two[0].severity == "urgent"
        streak = self.runs("failure", "timed_out", "startup_failure", "success", "failure")
        [three] = rules.workflow_failing(ctx(workflows=[daily], runs=streak), self.P)
        assert (three.severity, three.title) == ("urgent", "Nightly failed its last 3 runs")
        assert three.detail.startswith(f"Failing since {NOW - timedelta(days=2):%Y-%m-%d %H:%M}")
        relaxed = params("rule.workflow_failing", urgent_runs=4)
        found = rules.workflow_failing(ctx(workflows=[daily], runs=streak), relaxed)
        assert found[0].severity == "warn"

    def test_a_success_by_hand_clears_it_and_neutral_or_unfinished_runs_are_skipped(self) -> None:
        daily = flow(make_repo(), crons=["17 6 * * *"])
        retried = self.runs("failure") + self.runs("failure")
        retried[0].event, retried[0].conclusion = "workflow_dispatch", "success"
        retried[0].created_at = NOW + timedelta(hours=1)
        assert rules.workflow_failing(ctx(workflows=[daily], runs=retried), self.P) == []
        noise = self.runs("cancelled", "skipped", "failure")
        noise.insert(0, run(NOW + timedelta(hours=1), event="schedule", conclusion=None))
        noise[0].status = "in_progress"
        found = rules.workflow_failing(ctx(workflows=[daily], runs=noise), self.P)
        assert found[0].title == "Nightly failed its last run"

    @pytest.mark.parametrize(
        ("event", "branch", "where"),
        [
            ("push", "reports", "reports"),
            ("push", "v1.2.0", "v1.2.0"),
            ("release", "v1.2.0", "release"),
        ],
    )
    def test_a_deploy_branch_a_tag_or_a_release_counts_whether_scheduled_or_not(
        self, event, branch, where
    ) -> None:
        publish = flow(make_repo(default_branch="main"))
        failing = self.runs("failure", event=event, branch=branch)
        [found] = rules.workflow_failing(ctx(workflows=[publish], runs=failing), self.P)
        assert found.detail.endswith(f"the latest run on {where}.")

    @pytest.mark.parametrize(
        ("event", "branch"),
        [
            ("push", "main"),
            ("push", "dependabot/pip/jigkit-0.22.0"),
            ("pull_request", "topic"),
            ("pull_request_target", "topic"),
            ("dynamic", "main"),
        ],
    )
    def test_runs_other_rules_judge_are_left_alone(self, event, branch) -> None:
        workflow = flow(make_repo(default_branch="main"), crons=["0 6 * * *"])
        failing = self.runs("failure", "failure", event=event, branch=branch)
        assert rules.workflow_failing(ctx(workflows=[workflow], runs=failing), self.P) == []

    def test_forks_and_archived_repositories_are_left_alone_unless_asked(self) -> None:
        failing = self.runs("failure", "failure")
        items = [
            flow(make_repo("fork", fork=True), crons=["0 6 * * *"]),
            flow(make_repo("old", archived=True), crons=["0 6 * * *"]),
        ]
        assert rules.workflow_failing(ctx(workflows=items, runs=failing), self.P) == []
        with_forks = params("rule.workflow_failing", forks=True)
        assert len(rules.workflow_failing(ctx(workflows=items[:1], runs=failing), with_forks)) == 1

    def test_the_next_due_time_skips_crons_that_do_not_parse(self) -> None:
        assert rules.next_due(["17 6 * * *", "nonsense"], NOW) == datetime(
            2026, 12, 8, 6, 17, tzinfo=UTC
        )
        assert rules.next_due(["nonsense"], NOW) is None


async def test_the_ci_page_lists_scheduled_workflows_needing_attention_first(
    client, user, app, github
) -> None:
    from jigkit.db import session_scope

    from github_dashboard.models import utcnow

    github.queue_graphql(repos_page([repo_node("app"), repo_node("fork", isFork=True)]))
    assert await app.state.services.collector.run("repos")
    now = utcnow()
    async with session_scope(app.state.services.sessionmaker) as db:
        repos = {r.name: r for r in (await db.execute(select(Repo))).scalars()}
        app_id, fork_id = repos["app"].id, repos["fork"].id
        made = now - timedelta(days=60)

        def add_flow(github_id, name, repo_id, crons, state="active"):
            db.add(
                Workflow(
                    github_id=github_id,
                    repo_id=repo_id,
                    name=name,
                    path=f".github/workflows/{name.lower()}.yml",
                    state=state,
                    crons=crons,
                    created_at=made,
                )
            )

        def add_run(github_id, workflow, repo_id, event, conclusion, hours_ago):
            at = now - timedelta(hours=hours_ago)
            db.add(
                WorkflowRun(
                    github_id=github_id,
                    repo_id=repo_id,
                    workflow_github_id=workflow,
                    name="x",
                    event=event,
                    head_sha="c" * 40,
                    branch="main",
                    status="completed",
                    conclusion=conclusion,
                    url=f"https://github.test/runs/{github_id}",
                    created_at=at,
                    updated_at=at,
                )
            )

        add_flow(1, "Backup", app_id, ["*/30 * * * *"])
        add_flow(2, "Merge", app_id, ["*/30 * * * *"])
        add_flow(3, "Stale", app_id, ["0 6 * * *"], state="disabled_inactivity")
        add_flow(4, "CI", app_id, [])
        add_flow(5, "Sync", fork_id, ["*/30 * * * *"])
        add_flow(6, "Lost", app_id, ["*/30 * * * *"])
        add_run(10, 1, app_id, "schedule", "success", 0.2)
        add_run(11, 2, app_id, "schedule", "failure", 0.2)
        add_run(12, 2, app_id, "workflow_dispatch", "failure", 0.1)
        add_run(13, 2, app_id, "push", "success", 0.05)
        add_run(14, 5, fork_id, "schedule", "success", 0.2)

    every = (await client.get("/api/ci")).json()["schedules"]
    own = (await client.get("/api/ci", params={"include_forks": "false"})).json()["schedules"]

    assert [s["name"] for s in every] == ["Lost", "Merge", "Stale", "Backup", "Sync"]
    assert [s["name"] for s in own] == ["Lost", "Merge", "Stale", "Backup"]
    lost, merge, stale, backup = own
    assert (lost["overdue"], lost["failing"], lost["last_at"]) == (True, 0, None)
    assert (merge["failing"], merge["overdue"], merge["last_conclusion"]) == (2, False, "failure")
    assert merge["last_url"] == "https://github.test/runs/12"
    assert merge["url"] == "https://github.test/octo/app/actions/workflows/merge.yml"
    assert (stale["state"], stale["overdue"], stale["next_at"], stale["last_at"]) == (
        "disabled_inactivity",
        False,
        None,
        None,
    )
    assert (backup["failing"], backup["overdue"], backup["crons"]) == (0, False, ["*/30 * * * *"])
    assert backup["next_at"] is not None


class TestSlower:
    P = params("rule.ci_slower")

    def series(self, recent: int, before: int, count: int = 5, **extra) -> list[WorkflowRun]:
        return [
            run(NOW - timedelta(days=1, hours=i), duration=recent, **extra) for i in range(count)
        ] + [run(NOW - timedelta(days=10 + i), duration=before, **extra) for i in range(count)]

    def test_a_workflow_half_again_as_slow_is_a_warning(self) -> None:
        found = rules.slower(ctx([make_repo()], runs=self.series(300, 120)), self.P)
        assert [f.key for f in found] == ["ci_slower:app:1"]
        assert found[0].title == "CI got slower: 5.0 min, from 2.0 min"

    @pytest.mark.parametrize(
        ("recent", "before", "count"),
        [(170, 120, 5), (85, 30, 5), (300, 120, 4)],
    )
    def test_small_slowdowns_short_runs_and_few_runs_are_left_alone(
        self, recent, before, count
    ) -> None:
        assert (
            rules.slower(ctx([make_repo()], runs=self.series(recent, before, count)), self.P) == []
        )

    def test_failures_and_archived_or_unknown_repositories_are_left_alone(self) -> None:
        failed = self.series(300, 120, conclusion="failure")
        assert rules.slower(ctx([make_repo()], runs=failed), self.P) == []
        assert (
            rules.slower(ctx([make_repo(archived=True)], runs=self.series(300, 120)), self.P) == []
        )
        assert rules.slower(ctx([], runs=self.series(300, 120)), self.P) == []

    def test_seconds_read_as_seconds(self) -> None:
        assert rules._minutes(45) == "45 s"


class TestFlaky:
    P = params("rule.flaky")

    def test_runs_passing_only_on_a_rerun_add_up(self) -> None:
        runs = [run(NOW - timedelta(days=d), attempt=2) for d in (1, 3)] + [
            run(NOW - timedelta(days=40), attempt=2)
        ]
        found = rules.flaky(ctx([make_repo()], runs=runs), self.P)
        assert [(f.key, f.title) for f in found] == [
            ("flaky:app:1", "CI passed only on a re-run 2 times")
        ]

    def test_runs_that_passed_first_time_do_not_count(self) -> None:
        first_time = [run(NOW - timedelta(days=d)) for d in (1, 2, 3)]
        assert rules.flaky(ctx([make_repo()], runs=first_time), self.P) == []

    def test_one_rerun_failed_reruns_and_archived_repositories_are_left_alone(self) -> None:
        once = [run(NOW - timedelta(days=1), attempt=2)]
        failed = [run(NOW - timedelta(days=d), attempt=2, conclusion="failure") for d in (1, 2)]
        twice = [run(NOW - timedelta(days=d), attempt=3) for d in (1, 2)]
        assert rules.flaky(ctx([make_repo()], runs=once + failed), self.P) == []
        assert rules.flaky(ctx([make_repo(archived=True)], runs=twice), self.P) == []
        assert rules.flaky(ctx([], runs=twice), self.P) == []


class TestCiPage:
    async def test_the_page_sums_up_each_workflow(
        self, client, user, app, github: FakeGitHub
    ) -> None:
        from github_dashboard.models import utcnow

        now = utcnow()
        stamp = lambda delta: (now - delta).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
        await with_repo(app, github)
        github.on(
            "GET",
            "/repos/octo/app/actions/workflows",
            reply(200, {"workflows": [workflow_item(1, "Nightly")]}),
        )
        github.on(
            "GET",
            "/repos/octo/app/contents/.github/workflows/nightly.yml",
            reply_text(200, WORKFLOW_FILE),
        )
        runs = [
            run_item(
                1,
                created_at=stamp(timedelta(days=2)),
                run_started_at=stamp(timedelta(days=2)),
                updated_at=stamp(timedelta(days=2, minutes=-2)),
            ),
            run_item(
                2,
                conclusion="failure",
                created_at=stamp(timedelta(days=1)),
                run_started_at=stamp(timedelta(days=1)),
                updated_at=stamp(timedelta(days=1, minutes=-1)),
            ),
            run_item(3, conclusion="cancelled", created_at=stamp(timedelta(hours=5))),
            run_item(
                4,
                workflow_id=99,
                name="Gone",
                created_at=stamp(timedelta(days=20)),
                run_started_at=stamp(timedelta(days=20)),
                updated_at=stamp(timedelta(days=20, minutes=-4)),
            ),
            run_item(
                5,
                status="queued",
                conclusion=None,
                created_at=stamp(timedelta(minutes=3)),
                run_started_at=None,
            ),
        ]
        github.on("GET", "/repos/octo/app/actions/runs", reply(200, {"workflow_runs": runs}))
        for github_id in (2, 3, 4):
            labels = ["macos-15"] if github_id == 4 else None
            jobs = {"jobs": [job_item("build", labels)]}
            github.on("GET", f"/repos/octo/app/actions/runs/{github_id}/jobs", reply(200, jobs))
        first = [
            job_item("build"),
            job_item("lint", conclusion="failure"),
            job_item("setup", started_at=None),
        ]
        github.on("GET", "/repos/octo/app/actions/runs/1/jobs", reply(200, {"jobs": first}))
        collector = app.state.services.collector
        assert await collector.run("workflows") and await collector.run("runs")

        page = (await client.get("/api/ci")).json()

        assert page["summary"] == {"runs_7d": 4, "success_7d": 0.5, "minutes_7d": 8.0, "running": 1}
        flows = {f["name"]: f for f in page["workflows"]}
        nightly = flows["Nightly"]
        assert (nightly["scheduled"], nightly["state"], nightly["runs"]) == (True, "active", 4)
        assert (nightly["success_7d"], nightly["p50"], nightly["queue_p50"]) == (0.5, 120, 10)
        assert [p["conclusion"] for p in nightly["recent"]] == [
            "success",
            "failure",
            "cancelled",
            None,
        ]
        assert nightly["url"] == "https://github.test/octo/app/actions/workflows/nightly.yml"
        gone = flows["Gone"]
        assert (gone["state"], gone["url"], gone["success_7d"]) == (
            None,
            "https://github.test/octo/app/actions",
            None,
        )
        assert page["slowest_jobs"][0] == {
            "repo": "app",
            "private": False,
            "workflow": "CI",
            "job": "build",
            "p50": 120,
            "runs": 3,
        }
        assert {r["runner"]: r["jobs"] for r in page["runners"]} == {"linux": 4, "macos": 1}
        assert len(page["per_day"]) == 31
        assert sum(day["failures"] for day in page["per_day"]) == 1
        assert [r["status"] for r in page["running"]] == ["queued"]

    async def test_the_page_follows_its_switch(self, client, user) -> None:
        await client.put("/api/features/page.ci", json={"enabled": False})
        assert (await client.get("/api/ci")).status_code == 404

    def test_the_percentile_and_success_share(self) -> None:
        from github_dashboard.api.routers.ci import percentile, success

        assert percentile([], 0.5) is None
        assert percentile([5, 1, 3], 0.5) == 3
        assert percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 0.95) == 10
        assert success([WorkflowRun(status="completed", conclusion="skipped")]) is None


class TestFailures:
    async def test_a_failing_repository_does_not_stop_the_others(
        self, app, github: FakeGitHub
    ) -> None:
        github.queue_graphql(repos_page([repo_node("bad"), repo_node("good")]))
        assert await app.state.services.collector.run("repos")
        github.on("GET", "/repos/octo/bad/actions/runs", reply(502, {"message": "Server Error"}))
        github.on(
            "GET", "/repos/octo/good/actions/runs", reply(200, {"workflow_runs": [run_item(1)]})
        )
        github.on("GET", "/repos/octo/good/actions/runs/1/jobs", reply(200, {"jobs": [job_item()]}))
        github.on(
            "GET", "/repos/octo/bad/actions/workflows", reply(502, {"message": "Server Error"})
        )
        github.on(
            "GET",
            "/repos/octo/good/actions/workflows",
            reply(200, {"workflows": [workflow_item(1)]}),
        )
        github.on(
            "GET",
            "/repos/octo/good/contents/.github/workflows/ci.yml",
            reply_text(200, "on: push\n"),
        )
        collector = app.state.services.collector

        assert not await collector.run("runs")
        assert not await collector.run("workflows")

        assert [run.github_id for run in await stored(app, WorkflowRun)] == [1]
        assert len(await stored(app, WorkflowJob)) == 1
        assert [flow.github_id for flow in await stored(app, Workflow)] == [1]
        async with app.state.services.sessionmaker() as db:
            from github_dashboard.models import SyncState

            state = await db.get(SyncState, "runs")
        assert state.last_error == (
            "1 of 2 repositories failed; the first: "
            "bad: /repos/octo/bad/actions/runs: 502 Server Error"
        )

    async def test_a_run_whose_jobs_fail_is_retried_then_given_up_on(
        self, app, github: FakeGitHub, caplog
    ) -> None:
        await with_repo(app, github)
        github.on(
            "GET",
            "/repos/octo/app/actions/runs",
            reply(
                200,
                {
                    "workflow_runs": [
                        run_item(1, created_at="2026-12-06T09:00:00Z"),
                        run_item(2),
                        run_item(3),
                    ]
                },
            ),
        )
        github.on(
            "GET", "/repos/octo/app/actions/runs/1/jobs", reply(502, {"message": "Server Error"})
        )
        github.on(
            "GET", "/repos/octo/app/actions/runs/2/jobs", reply(404, {"message": "Not Found"})
        )
        github.on("GET", "/repos/octo/app/actions/runs/3/jobs", reply(200, {"jobs": [job_item()]}))
        collector = app.state.services.collector

        assert not await collector.run("runs")
        read = {run.github_id: run.jobs_read for run in await stored(app, WorkflowRun)}
        assert read == {1: False, 2: True, 3: True}
        assert not await collector.run("runs")
        assert await collector.run("runs")
        assert {run.github_id: run.jobs_read for run in await stored(app, WorkflowRun)}[1] is True
        assert "giving up on the jobs of app run 1" in caplog.text
        assert actions._job_read_failures == {}


async def test_the_ci_page_can_leave_forks_out_of_every_part(client, user, app, github) -> None:
    github.queue_graphql(repos_page([repo_node("own"), repo_node("fork", isFork=True)]))
    assert await app.state.services.collector.run("repos")
    from github_dashboard.models import utcnow

    created = (utcnow() - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for number, name in ((1, "own"), (2, "fork")):
        github.on(
            "GET",
            f"/repos/octo/{name}/actions/runs",
            reply(
                200,
                {
                    "workflow_runs": [
                        run_item(
                            number, created_at=created, run_started_at=created, updated_at=created
                        )
                    ]
                },
            ),
        )
        github.on("GET", f"/repos/octo/{name}/actions/runs/{number}/jobs", reply(200, {"jobs": []}))
    assert await app.state.services.collector.run("runs")

    every = (await client.get("/api/ci")).json()
    own = (await client.get("/api/ci", params={"include_forks": "false"})).json()

    assert (every["summary"]["runs_7d"], own["summary"]["runs_7d"]) == (2, 1)
    assert [w["repo"] for w in own["workflows"]] == ["own"]
    assert sum(day["runs"] for day in own["per_day"]) == 1


async def test_slowest_jobs_weigh_each_jobs_latest_runs_whenever_they_were(
    client, user, app, github
) -> None:
    from github_dashboard.models import utcnow

    now = utcnow()
    stamp = lambda delta: (now - delta).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    await with_repo(app, github)
    # build: twelve runs, the oldest two slow; only the latest ten count.
    runs = [run_item(n, created_at=stamp(timedelta(days=n))) for n in range(1, 13)]
    # release: three slow runs, three weeks ago; still a slow job.
    runs += [
        run_item(40 + n, name="Release", created_at=stamp(timedelta(days=20 + n))) for n in range(3)
    ]
    # Dependabot's own jobs, and one long deploy, count for nothing.
    runs += [
        run_item(20 + n, event="dynamic", created_at=stamp(timedelta(days=n))) for n in range(1, 4)
    ]
    runs += [run_item(30, created_at=stamp(timedelta(hours=1)))]
    github.on("GET", "/repos/octo/app/actions/runs", reply(200, {"workflow_runs": runs}))
    slow = job_item("build", completed_at="2026-12-06T10:30:20Z")
    for n in range(1, 13):
        github.on(
            "GET",
            f"/repos/octo/app/actions/runs/{n}/jobs",
            reply(200, {"jobs": [slow if n > 10 else job_item("build")]}),
        )
    for n in range(3):
        github.on(
            "GET",
            f"/repos/octo/app/actions/runs/{40 + n}/jobs",
            reply(200, {"jobs": [job_item("publish", completed_at="2026-12-06T10:10:20Z")]}),
        )
    for n in range(1, 4):
        github.on(
            "GET", f"/repos/octo/app/actions/runs/{20 + n}/jobs", reply(200, {"jobs": [slow]})
        )
    long = job_item("deploy", completed_at="2026-12-06T11:00:20Z")
    github.on("GET", "/repos/octo/app/actions/runs/30/jobs", reply(200, {"jobs": [long]}))
    assert await app.state.services.collector.run("runs")

    page = (await client.get("/api/ci")).json()

    assert page["slowest_jobs"] == [
        {
            "repo": "app",
            "private": False,
            "workflow": "Release",
            "job": "publish",
            "p50": 600,
            "runs": 3,
        },
        {"repo": "app", "private": False, "workflow": "CI", "job": "build", "p50": 120, "runs": 10},
    ]
