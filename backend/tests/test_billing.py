"""Actions' bill: the billing job, the month's sums, the spend rule, and the CI page's card."""

from datetime import UTC, datetime, timedelta

import pytest
from fakes import FakeGitHub, reply, repo_node, repos_page

from github_dashboard import features
from github_dashboard.billing import month_key, summarize
from github_dashboard.models import Repo, UsageItem
from github_dashboard.rules import Context, spend

NOW = datetime(2026, 12, 11, 0, tzinfo=UTC)  # ten days into a 31-day month


def item(sku="Actions Linux", quantity=100.0, price=0.006, repo="secret", unit="Minutes", net=0.0):
    return UsageItem(
        month="2026-12",
        date=NOW,
        product="actions",
        sku=sku,
        unit=unit,
        quantity=quantity,
        price=price,
        gross=quantity * price,
        discount=quantity * price - net,
        net=net,
        repo=repo,
    )


def line(sku="Actions Linux", quantity=10.0, price=0.006, repo="secret", unit="Minutes", net=0.0):
    return {
        "date": "2026-12-02T00:00:00Z",
        "product": "actions",
        "sku": sku,
        "quantity": quantity,
        "unitType": unit,
        "pricePerUnit": price,
        "grossAmount": quantity * price,
        "discountAmount": quantity * price - net,
        "netAmount": net,
        "repositoryName": repo,
    }


class TestSummary:
    def test_private_minutes_weigh_by_price_and_public_ones_are_free(self) -> None:
        month = summarize(
            [
                item(quantity=100),
                item("Actions macOS 3-core", 10, 0.062),
                item(quantity=500, repo="open"),
                item(quantity=20, repo=None),
                item("Actions storage", 2400, 0.000336, unit="GigabyteHours"),
                item("Actions storage", 9999, 0.000336, unit="GigabyteHours", repo="open"),
            ],
            {"secret"},
            NOW,
        )
        assert (month.month, month.days_elapsed, month.days_in_month) == ("2026-12", 10.0, 31)
        assert month.billable == pytest.approx(100 + 10 * 0.062 / 0.006 + 20, abs=0.1)
        assert month.forecast == pytest.approx(month.billable / 10 * 31, abs=0.1)
        assert month.public_minutes == 500
        assert month.storage_gb == pytest.approx(2400 / 240, abs=0.001)
        mac = next(r for r in month.runners if r.sku == "Actions macOS 3-core")
        assert (mac.minutes, mac.billable) == (10, pytest.approx(103.3, abs=0.1))

    def test_without_a_linux_line_linux_is_priced_by_default(self) -> None:
        month = summarize([item("Actions Windows", 6, 0.012)], {"secret"}, NOW)
        assert month.billable == pytest.approx(12.0)

    def test_net_and_gross_add_up_and_the_first_hour_counts(self) -> None:
        start = datetime(2026, 12, 1, tzinfo=UTC)
        month = summarize([item(quantity=60, net=0.25)], {"secret"}, start)
        assert (month.net, month.gross) == (0.25, 0.36)
        assert month.days_elapsed == pytest.approx(1 / 24, abs=0.01)
        assert month_key(start) == "2026-12"


class TestSpendRule:
    P = features.BY_KEY["rule.actions_spend"].params

    def ctx(self, usage) -> Context:
        repos = [Repo(name="secret", private=True), Repo(name="open", private=False)]
        return Context(
            now=NOW,
            owner="octo",
            repos=repos,
            jobs={},
            needed_jobs=set(),
            rate={},
            token_expires_at=None,
            usage=usage,
        )

    def test_a_charge_is_urgent_and_an_overrun_or_full_storage_a_warning(self) -> None:
        found = spend.over(
            self.ctx(
                [
                    item(quantity=900, net=1.5),
                    item("Actions storage", 240 * 0.6, 0.000336, unit="GigabyteHours"),
                ]
            ),
            self.P,
        )
        assert [(f.key, f.severity) for f in found] == [
            ("actions_spend:charged:2026-12", "urgent"),
            ("actions_spend:minutes:2026-12", "warn"),
            ("actions_spend:storage:2026-12", "warn"),
        ]
        assert found[0].title == "GitHub is charging $1.50 for Actions this month"
        assert found[1].title == "On course for 2790 of 2000 included minutes"
        assert found[2].title == "Actions storage averages 600 MB, over the 500 MB included"

    def test_a_month_within_the_allowance_or_unread_raises_nothing(self) -> None:
        assert (
            spend.over(self.ctx([item(quantity=600), item(quantity=99999, repo="open")]), self.P)
            == []
        )
        assert spend.over(self.ctx([]), self.P) == []


async def test_the_job_replaces_the_month_and_the_page_shows_it(
    client, user, app, github: FakeGitHub
) -> None:
    github.queue_graphql(
        repos_page(
            [
                repo_node("secret", isPrivate=True),
                repo_node("open"),
                repo_node("upstream", isFork=True),
            ]
        )
    )
    collector = app.state.services.collector
    assert await collector.run("repos")
    github.on(
        "GET",
        "/users/octo/settings/billing/usage",
        reply(
            200,
            {
                "usageItems": [
                    line(quantity=50),
                    line(quantity=70, repo="open"),
                    line(quantity=30, repo="upstream"),
                ]
            },
        ),
    )
    assert await collector.run("billing")
    github.on(
        "GET",
        "/users/octo/settings/billing/usage",
        reply(200, {"usageItems": [line(quantity=60), line(quantity=40, repo="upstream")]}),
    )
    assert await collector.run("billing")
    sent = [r for r in github.requests if r.url.path.endswith("/billing/usage")][-1]
    from github_dashboard.models import utcnow

    assert sent.url.params["month"] == str(utcnow().month)

    usage = (await client.get("/api/ci")).json()["usage"]
    assert (usage["billable"], usage["public_minutes"], usage["included_minutes"]) == (
        60.0,
        40.0,
        2000,
    )
    assert usage["runners"] == [{"sku": "Actions Linux", "minutes": 100.0, "billable": 60.0}]
    assert usage["included_storage_gb"] == 0.5
    without_forks = (await client.get("/api/ci", params={"include_forks": "false"})).json()["usage"]
    assert (without_forks["public_minutes"], without_forks["runners"][0]["minutes"]) == (0.0, 60.0)


async def test_the_page_has_no_usage_before_the_billing_job(client, user) -> None:
    assert (await client.get("/api/ci")).json()["usage"] is None


async def test_spend_findings_are_categorised(client, user, app, github) -> None:
    github.queue_graphql(repos_page([repo_node("secret", isPrivate=True)]))
    collector = app.state.services.collector
    await collector.run("repos")
    github.on(
        "GET", "/users/octo/settings/billing/usage", reply(200, {"usageItems": [line(net=0.5)]})
    )
    await collector.run("billing")
    await collector.run("findings")
    (finding,) = (await client.get("/api/findings")).json()["open"]
    assert (finding["category"], finding["severity"]) == ("spend", "urgent")


async def test_a_finding_of_a_rule_no_longer_known_has_no_category(client, user, app) -> None:
    from jigkit.db import session_scope

    from github_dashboard.findings import record
    from github_dashboard.rules import Finding as Found

    async with session_scope(app.state.services.sessionmaker) as db:
        await record(
            db,
            [Found(key="old", rule="rule.retired", severity="info", title="t")],
            NOW - timedelta(minutes=1),
        )
    (finding,) = (await client.get("/api/findings")).json()["open"]
    assert finding["category"] is None
