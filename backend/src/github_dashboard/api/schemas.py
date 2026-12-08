"""Every request and response body. The interface's TypeScript types are generated from these
through the OpenAPI schema (`make openapi`), so a change here shows up there as a type error."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class Out(BaseModel):
    """A response read straight from a table's row."""

    model_config = ConfigDict(from_attributes=True)


class SetupState(BaseModel):
    """Whether the first account still has to be made."""

    required: bool


class SetupIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    login: str = Field(min_length=1, max_length=100)
    password: str = Field(max_length=200)


class LoginIn(BaseModel):
    login: str = Field(max_length=100)
    password: str = Field(max_length=200)


class Me(BaseModel):
    """The user logged in, as the interface sees them."""

    id: int
    name: str
    login: str
    #: Whether a test notification can be sent: NOTIFY_URL is set.
    notifications: bool


class MeUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class PasswordChange(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(max_length=200)


class SessionOut(Out):
    id: int
    created_at: datetime
    last_seen_at: datetime
    user_agent: str
    current: bool = False


class PasskeyOut(Out):
    id: int
    label: str
    created_at: datetime
    last_used_at: datetime | None


class PasskeyIn(BaseModel):
    """A passkey to add: the authenticator's answer, as the browser serialises it."""

    label: str = Field(min_length=1, max_length=100)
    credential: dict[str, Any]


class PasskeyLogin(BaseModel):
    credential: dict[str, Any]


class PullCounts(BaseModel):
    """A repository's open pull requests by who opened them."""

    dependabot: int = 0
    #: Opened by the owner.
    mine: int = 0
    #: Opened by anyone else, people or other bots.
    others: int = 0


class RepoOut(BaseModel):
    """One repository's row on the Repos page."""

    name: str
    url: str
    description: str | None
    private: bool
    fork: bool
    archived: bool
    parent: str | None
    language: str | None
    stars: int
    #: None until the first sync that reads it.
    open_issues: int | None
    created_at: datetime
    pushed_at: datetime | None
    default_branch: str | None
    head_sha: str | None
    head_at: datetime | None
    ci_state: str | None
    release_tag: str | None
    release_at: datetime | None
    pulls: PullCounts
    #: When GitHub turns Dependabot alerts off for want of activity: a year after the last push.
    alerts_pause_at: datetime


class FeatureOut(BaseModel):
    """A feature's switch and thresholds, with their defaults."""

    key: str
    kind: str
    enabled: bool
    default: bool
    params: dict[str, int | float | bool | str]
    defaults: dict[str, int | float | bool | str]


class FeatureIn(BaseModel):
    enabled: bool
    params: dict[str, int | float | bool | str] = Field(default_factory=dict)


class JobOut(BaseModel):
    """How one collector job last went."""

    name: str
    #: Seconds between runs.
    every: float
    #: Whether an enabled feature needs it; a job nothing needs is skipped.
    needed: bool
    last_started_at: datetime | None
    last_success_at: datetime | None
    last_error_at: datetime | None
    last_error: str | None
    failures: int


class RateOut(BaseModel):
    resource: str
    limit: int
    remaining: int
    reset: datetime


class WebhookEventOut(BaseModel):
    """How many signed deliveries of one event arrived in the last day."""

    event: str
    count: int


class WebhookOut(BaseModel):
    """How GitHub's webhook deliveries are arriving."""

    #: Whether a webhook port and secret are set.
    configured: bool
    #: Whether a signed delivery arrived in the last day, so polling is slowed to a safety net.
    live: bool
    last_at: datetime | None
    last_event: str | None
    last_outcome: str | None
    #: Signed deliveries of the last day, by event, the most frequent first.
    events: list[WebhookEventOut]
    #: Deliveries of the last day refused for a missing or wrong signature.
    refused: int


class StatusOut(BaseModel):
    """What the collector is doing and what it is configured with."""

    owner: str | None
    #: Whether a token and an owner are set, so there is anything to collect.
    configured: bool
    packages_token: bool
    heartbeat: bool
    collector_enabled: bool
    token_expires_at: datetime | None
    rate: list[RateOut]
    jobs: list[JobOut]
    webhook: WebhookOut


class FindingOut(Out):
    """Something that needs attention."""

    id: int
    rule: str
    repo: str | None
    severity: str
    title: str
    detail: str
    url: str | None
    first_seen_at: datetime
    last_seen_at: datetime
    resolved_at: datetime | None
    snoozed_until: datetime | None
    acknowledged_at: datetime | None
    #: Whether its repository is a fork.
    fork: bool = False
    #: What it is about: ``ci``, ``dependabot``, ``pulls``, ``repos``, ``spend`` or
    #: ``collector``; None for a rule no longer known.
    category: str | None = None


class FindingsOut(BaseModel):
    """The Attention page: what is open, what is hidden for now, what resolved lately."""

    open: list[FindingOut]
    #: Snoozed or acknowledged.
    muted: list[FindingOut]
    #: Resolved within the last day.
    resolved: list[FindingOut]


class SnoozeIn(BaseModel):
    days: int = Field(ge=1, le=365)


class PullOut(BaseModel):
    """An open pull request on the PRs page."""

    repo: str
    number: int
    title: str
    url: str
    author: str | None
    draft: bool
    labels: list[str]
    check_state: str | None
    created_at: datetime
    updated_at: datetime
    #: ``review`` (someone else's), ``mine``, ``dependabot``, ``bot`` (another bot's), or
    #: ``elsewhere`` (the owner's, on someone else's repository).
    group: str
    #: Whether its repository is a fork.
    fork: bool
    #: For Dependabot's: what the daily merge job does with it (merge, pending, failing,
    #: majors, held, no_checks).
    verdict: str | None
    #: ``attention`` when it waits on the owner, ``waiting`` when on something else (checks
    #: running, a draft, a hold), ``automatic`` when the merge job will merge it.
    action: str
    #: Why: ``review``, ``ready``, ``fix_checks``, ``migrate``, ``no_checks``, ``checks_running``,
    #: ``draft``, ``held``, ``fork``, ``auto_merge``, and for the owner's on others'
    #: repositories ``changes_requested``, ``approved`` or ``awaiting_review``.
    reason: str


class RunPoint(BaseModel):
    """One run, as a mark in a workflow's history."""

    conclusion: str | None
    status: str
    duration: int | None
    created_at: datetime
    url: str


class WorkflowStats(BaseModel):
    """One workflow on the CI page, over the last 30 days."""

    repo: str
    #: Whether its repository is a fork.
    fork: bool
    name: str
    #: The workflow's state on GitHub, or None for runs of a workflow no longer listed.
    state: str | None
    url: str
    scheduled: bool
    runs: int
    #: Share of completed runs that succeeded, cancelled and skipped ones left out; None
    #: without any.
    success_7d: float | None
    success_30d: float | None
    #: Seconds, over successful runs.
    p50: int | None
    p95: int | None
    #: Median seconds a job waited for a runner.
    queue_p50: int | None
    #: The latest runs, the oldest first.
    recent: list[RunPoint]


class ScheduleOut(BaseModel):
    """A workflow that runs on a schedule, on the CI page."""

    repo: str
    fork: bool
    name: str
    url: str
    #: The workflow's state on GitHub: ``active``, or how it was disabled.
    state: str
    #: Its cron expressions, in UTC.
    crons: list[str]
    #: Its latest scheduled or hand-started run in the last 30 days; None without one.
    last_at: datetime | None
    last_status: str | None
    last_conclusion: str | None
    last_url: str | None
    #: Its own runs that failed since its last success, as the workflow-failing rule counts them.
    failing: int
    #: Whether it has not run since it was last due, by the overdue rule's grace.
    overdue: bool
    #: When it is next due; None when no cron parses.
    next_at: datetime | None


class SlowJob(BaseModel):
    repo: str
    #: Whether its repository is private, so its minutes count against the plan's allowance.
    private: bool
    workflow: str
    job: str
    p50: int
    runs: int


class RunnerUse(BaseModel):
    runner: str
    minutes: float
    jobs: int


class DayCount(BaseModel):
    date: str
    runs: int
    failures: int


class RunningRun(BaseModel):
    repo: str
    name: str
    status: str
    created_at: datetime
    url: str


class CiSummary(BaseModel):
    runs_7d: int
    success_7d: float | None
    #: Runner minutes of the last 7 days, from the jobs read so far.
    minutes_7d: float
    running: int


class UsageRunner(BaseModel):
    sku: str
    minutes: float
    billable: float


class UsageOut(BaseModel):
    """GitHub Actions' bill for the month so far, against the plan's allowance."""

    month: str
    days_elapsed: float
    days_in_month: int
    runners: list[UsageRunner]
    #: Private repositories' minutes in Linux minutes, so far and at this pace by month's end.
    billable: float
    forecast: float
    included_minutes: int
    #: Minutes in public repositories, which are free.
    public_minutes: float
    storage_gb: float
    included_storage_gb: float
    #: What GitHub charges this month, and what it would without the allowance.
    net: float
    gross: float


class CiOut(BaseModel):
    """The CI page."""

    summary: CiSummary
    #: None until the billing job has read the month.
    usage: UsageOut | None
    workflows: list[WorkflowStats]
    #: Every scheduled workflow, the ones needing attention first.
    schedules: list[ScheduleOut]
    slowest_jobs: list[SlowJob]
    runners: list[RunnerUse]
    per_day: list[DayCount]
    running: list[RunningRun]
