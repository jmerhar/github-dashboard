"""The database's tables, on jigkit's declarative base.

jigkit's base names every constraint deterministically, so migrations generated on different
machines agree; ``UtcDateTime`` keeps times timezone-aware in SQLite; the session and passkey
tables take their columns from jigkit's mixins and add who they belong to. The rest is what the
collector keeps from GitHub, and the settings changed in the interface.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from jigkit.auth.passkeys import PasskeyMixin
from jigkit.auth.sessions import SessionMixin
from jigkit.models import Base, TimestampMixin, UtcDateTime, utcnow
from sqlalchemy import (
    JSON,
    Boolean,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

__all__ = [
    "Base",
    "ExternalPull",
    "Finding",
    "Passkey",
    "PullRequest",
    "Repo",
    "Session",
    "Setting",
    "SyncState",
    "UsageItem",
    "User",
    "WebhookDelivery",
    "Workflow",
    "WorkflowJob",
    "WorkflowRun",
    "utcnow",
]


class User(TimestampMixin, Base):
    """Someone who logs in."""

    __tablename__ = "user"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    login: Mapped[str] = mapped_column(String(100), unique=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    #: The handle their passkeys carry in place of anything that identifies them; made with the
    #: first passkey.
    webauthn_handle: Mapped[bytes | None] = mapped_column(
        LargeBinary(64), unique=True, nullable=True
    )


class Session(SessionMixin, Base):
    """A browser that is logged in."""

    __tablename__ = "session"

    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), index=True)

    user: Mapped[User] = relationship(lazy="joined")


class Passkey(PasskeyMixin, Base):
    """A passkey someone logs in with instead of their password."""

    __tablename__ = "passkey"

    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), index=True)

    user: Mapped[User] = relationship(lazy="joined")


class Repo(Base):
    """One of the owner's repositories, as the last sync saw it."""

    __tablename__ = "repo"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: GitHub's own id, which survives a rename.
    github_id: Mapped[int] = mapped_column(Integer, unique=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    url: Mapped[str] = mapped_column(String(300))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    private: Mapped[bool] = mapped_column(Boolean)
    fork: Mapped[bool] = mapped_column(Boolean)
    archived: Mapped[bool] = mapped_column(Boolean)
    #: The upstream repository of a fork, as ``owner/name``.
    parent: Mapped[str | None] = mapped_column(String(200), nullable=True)
    language: Mapped[str | None] = mapped_column(String(50), nullable=True)
    stars: Mapped[int] = mapped_column(Integer, default=0)
    #: None until the first sync that reads it.
    open_issues: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime)
    #: The last push to any branch or tag; None for an empty repository.
    pushed_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    default_branch: Mapped[str | None] = mapped_column(String(200), nullable=True)
    #: The default branch's head commit, when it was made, and its combined check state
    #: (GitHub's SUCCESS, FAILURE, ERROR, PENDING or EXPECTED; None when it has no checks).
    head_sha: Mapped[str | None] = mapped_column(String(40), nullable=True)
    head_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    ci_state: Mapped[str | None] = mapped_column(String(20), nullable=True)
    release_tag: Mapped[str | None] = mapped_column(String(100), nullable=True)
    release_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    #: When a Dependabot pull request was last merged or closed here, which restarts GitHub's
    #: clock towards pausing Dependabot's version updates; None when none was among the most
    #: recent the sync looked at.
    dependabot_closed_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    #: When a sync last saw it.
    synced_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)

    pull_requests: Mapped[list[PullRequest]] = relationship(
        back_populates="repo", cascade="all, delete-orphan", passive_deletes=True
    )


class PullRequest(Base):
    """An open pull request; the set is replaced on each sync."""

    __tablename__ = "pull_request"
    __table_args__ = (UniqueConstraint("repo_id", "number"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("repo.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(500))
    url: Mapped[str] = mapped_column(String(300))
    #: The author's login, and whether that account is a bot (GitHub App accounts).
    author: Mapped[str | None] = mapped_column(String(100), nullable=True)
    author_is_bot: Mapped[bool] = mapped_column(Boolean, default=False)
    draft: Mapped[bool] = mapped_column(Boolean, default=False)
    labels: Mapped[list[str]] = mapped_column(JSON, default=list)
    head_sha: Mapped[str] = mapped_column(String(40))
    #: The head commit's combined check state, as on :attr:`Repo.ci_state`.
    check_state: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime)

    repo: Mapped[Repo] = relationship(back_populates="pull_requests")


class ExternalPull(Base):
    """An open pull request the owner opened on someone else's repository; the set is replaced
    on each sync."""

    __tablename__ = "external_pull"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: The repository, as ``owner/name``.
    repo: Mapped[str] = mapped_column(String(200))
    number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(500))
    url: Mapped[str] = mapped_column(String(300))
    draft: Mapped[bool] = mapped_column(Boolean, default=False)
    #: GitHub's review decision: ``APPROVED``, ``CHANGES_REQUESTED``, ``REVIEW_REQUIRED``, or
    #: None where the repository asks for none.
    review: Mapped[str | None] = mapped_column(String(30), nullable=True)
    check_state: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime)


class WebhookDelivery(Base):
    """One delivery of GitHub's webhook; the newest few hundred are kept."""

    __tablename__ = "webhook_delivery"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: GitHub's id for the delivery, the same on a redelivery.
    delivery: Mapped[str] = mapped_column(String(100))
    event: Mapped[str] = mapped_column(String(50))
    #: The repository it is about, when it names one of the owner's.
    repo: Mapped[str | None] = mapped_column(String(200), nullable=True)
    received_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    #: ``accepted`` (it queued a refresh), ``ignored`` (signed, but nothing to refresh) or
    #: ``bad_signature`` (refused).
    outcome: Mapped[str] = mapped_column(String(20))


class SyncState(Base):
    """How one collector job last went."""

    __tablename__ = "sync_state"

    job: Mapped[str] = mapped_column(String(50), primary_key=True)
    last_started_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    last_error_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Failures since the last success, and when the first of them happened.
    failures: Mapped[int] = mapped_column(Integer, default=0)
    failing_since: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)


class Workflow(Base):
    """A GitHub Actions workflow of a repository."""

    __tablename__ = "workflow"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    github_id: Mapped[int] = mapped_column(Integer, unique=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("repo.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    path: Mapped[str] = mapped_column(String(300))
    #: GitHub's ``active``, ``disabled_inactivity``, ``disabled_manually`` or ``disabled_fork``.
    state: Mapped[str] = mapped_column(String(30))
    #: The cron expressions of its ``schedule`` trigger; empty when it has none.
    crons: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime)

    repo: Mapped[Repo] = relationship()


class WorkflowRun(Base):
    """One run of a workflow, as its latest attempt left it."""

    __tablename__ = "workflow_run"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    github_id: Mapped[int] = mapped_column(Integer, unique=True)
    repo_id: Mapped[int] = mapped_column(ForeignKey("repo.id", ondelete="CASCADE"), index=True)
    #: The workflow's GitHub id (``Workflow.github_id``); a run can outlive its workflow.
    workflow_github_id: Mapped[int] = mapped_column(Integer, index=True)
    name: Mapped[str] = mapped_column(String(200))
    event: Mapped[str] = mapped_column(String(50))
    branch: Mapped[str | None] = mapped_column(String(200), nullable=True)
    head_sha: Mapped[str] = mapped_column(String(40))
    #: ``queued``, ``in_progress``, ``completed`` and GitHub's other states.
    status: Mapped[str] = mapped_column(String(30))
    conclusion: Mapped[str | None] = mapped_column(String(30), nullable=True)
    #: Above 1 when it was re-run.
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    url: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, index=True)
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime)
    #: Wall-clock seconds from its start to its end, once completed.
    duration: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: Whether its jobs have been read, which happens once it completes.
    jobs_read: Mapped[bool] = mapped_column(Boolean, default=False)

    repo: Mapped[Repo] = relationship()
    jobs: Mapped[list[WorkflowJob]] = relationship(
        back_populates="run", cascade="all, delete-orphan", passive_deletes=True
    )


class WorkflowJob(Base):
    """One job of a completed run."""

    __tablename__ = "workflow_job"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(
        ForeignKey("workflow_run.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(300))
    conclusion: Mapped[str | None] = mapped_column(String(30), nullable=True)
    #: The runner it ran on: ``linux``, ``linux-arm``, ``macos``, ``windows`` or ``self-hosted``.
    runner: Mapped[str] = mapped_column(String(30))
    #: Seconds it waited for a runner, and seconds it ran.
    queued: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration: Mapped[int | None] = mapped_column(Integer, nullable=True)

    run: Mapped[WorkflowRun] = relationship(back_populates="jobs")


class UsageItem(Base):
    """One line of GitHub's billing usage: a day's use of one product by one repository."""

    __tablename__ = "usage_item"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: The billing month it belongs to, as ``YYYY-MM``.
    month: Mapped[str] = mapped_column(String(7), index=True)
    date: Mapped[datetime] = mapped_column(UtcDateTime)
    product: Mapped[str] = mapped_column(String(50))
    #: GitHub's name for what was used, such as ``Actions Linux`` or ``Actions storage``.
    sku: Mapped[str] = mapped_column(String(100))
    #: ``Minutes``, ``GigabyteHours`` and the like.
    unit: Mapped[str] = mapped_column(String(50))
    quantity: Mapped[float] = mapped_column(Float)
    price: Mapped[float] = mapped_column(Float)
    gross: Mapped[float] = mapped_column(Float)
    #: What the included allowance (or a public repository's free use) covered.
    discount: Mapped[float] = mapped_column(Float)
    #: What is charged.
    net: Mapped[float] = mapped_column(Float)
    repo: Mapped[str | None] = mapped_column(String(100), nullable=True)


class Finding(Base):
    """Something that needs attention, as a rule found it, from when it was first seen until it
    resolved. A key that comes back after resolving starts a new row, with a fresh history."""

    __tablename__ = "finding"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    #: Stable across rounds, such as ``ci_failing:my-repo``; open rows have distinct keys.
    key: Mapped[str] = mapped_column(String(300), index=True)
    #: The feature key of the rule that raised it.
    rule: Mapped[str] = mapped_column(String(100))
    repo: Mapped[str | None] = mapped_column(String(100), nullable=True)
    #: ``urgent``, ``warn`` or ``info``.
    severity: Mapped[str] = mapped_column(String(10))
    title: Mapped[str] = mapped_column(String(300))
    detail: Mapped[str] = mapped_column(Text, default="")
    url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(UtcDateTime)
    last_seen_at: Mapped[datetime] = mapped_column(UtcDateTime)
    resolved_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True, index=True)
    #: Hidden until then.
    snoozed_until: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    #: Hidden until it resolves or grows more severe.
    acknowledged_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    #: When an urgent notification went out for it.
    notified_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)


class Setting(Base):
    """A value changed in the interface, overriding the default: a feature's switch and
    thresholds, keyed by the feature."""

    __tablename__ = "setting"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSON)
