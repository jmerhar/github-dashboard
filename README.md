# GitHub Dashboard

One page for everything that needs attention across a GitHub account's repositories.

A FastAPI backend and a Svelte interface, built on
[jigkit](https://github.com/jmerhar/jigkit) for its foundations and
[devtools](https://github.com/jmerhar/devtools) for its build tooling, and shipped as one
container image.

## Running it

```bash
curl -O https://raw.githubusercontent.com/jmerhar/github-dashboard/main/docker-compose.yml
docker compose up -d
```

Set `GITHUB_OWNER` and `GITHUB_TOKEN` first, then open http://127.0.0.1:8000 and make the first
account. The settings are environment variables, each explained in `docker-compose.yml`; the data
lives in `./data`.

## What it shows

- **Attention**, the home page: everything the rules below found, most urgent first, each
  labelled by what it is about (CI, pull requests, Dependabot, repositories, spend, the
  collector) and filterable by it. Each can be snoozed for a week or a month, or acknowledged
  until it changes.
- **Repositories:** every repository of the owner with its default branch's combined check
  state, open pull requests (Dependabot's, the owner's, everyone else's), open issues, last
  push, the date GitHub pauses Dependabot alerts (a year after the last push), and the latest
  release.
- **Pull requests:** every open one, and the owner's own on others' repositories, in three
  sections: those that need the owner (to review, merge, fix, migrate, or answer requested
  changes), those waiting on something else, and Dependabot's that a daily merge job will
  merge; each says who opened it and why it is where it is.
- **CI:** for the last 30 days, each workflow's success rate, median and p95 run time, time
  waiting for a runner and its latest runs; every scheduled workflow with its last run, its
  failures in a row, whether it is overdue and when it is next due; runs per day, what is running now, the slowest jobs
  (the median of each job's latest ten successful runs, private repositories marked), and the month's Actions minutes against the
  plan's allowance, with a forecast and what GitHub charges.
Every page reads its data again as soon as the collector stores something new, each minute
while it is in view, and when it comes back into view.

- **Show forks:** a switch in the header, kept per browser, leaves forks and everything about
  them out of every page, the CI page's totals and charts included.
- **Settings:** each collector job's last run and error, the rate limit left, the token's expiry,
  how the webhook's deliveries are arriving, and a switch and thresholds for every page, rule and
  notification. A page switched off disappears and its polling stops.

### Rules

| Rule | Severity | Raised when |
|---|---|---|
| CI failing | urgent | the checks on a default branch failed |
| Collector health | urgent | a job has failed for an hour, a rate limit is spent, the token expires within 14 days, or a configured webhook has delivered nothing for a day |
| Dependabot pause | warning, then urgent | no Dependabot pull request merged or closed for 30 days (urgent from 75); GitHub pauses version updates at 90 |
| Dependabot left open | warning | a Dependabot pull request a merge job leaves: labelled `hold`, a `-majors` group, failing, pending for two days, or without checks |
| Pull requests waiting | warning | someone else's pull request, one of the owner's open for 14 days, or one of the owner's on someone else's repository with changes requested or failing checks |
| Idle repositories | info | no push for a year |
| Workflow disabled | urgent, or warning | GitHub disabled a workflow for inactivity (urgent), or someone disabled it |
| Schedule overdue | urgent | a scheduled workflow has not run since its cron last fired more than 24 hours ago (GitHub starts scheduled runs hours late when busy) |
| Workflow failing | warning, then urgent | a workflow's latest run of its own failed: a scheduled job, a release, or a push to a tag or a branch other than the default, such as a deploy branch (urgent from two in a row); a successful run started by hand clears it |
| CI slower | warning | a workflow's median successful run of the last 7 days is 50% slower than the 30 days before, and a minute at least |
| Flaky CI | warning | a workflow passed only on a re-run twice in 30 days |
| Actions spend | urgent, or warning | GitHub charges for Actions this month (urgent); private repositories' minutes head past the 2,000 included, or storage passes the 500 MB included |

Forks are left out of the Dependabot and workflow rules unless their `forks` threshold is set:
GitHub does not run an upstream's schedules in a fork, and a fork's dependencies are usually its
upstream's business.

### Notifications

With `NOTIFY_URL` set, an urgent finding is sent as soon as it appears, once, and a daily digest
lists what is open, what is new and what resolved. Snoozed and acknowledged findings are left
out of both.

## The token

A fine-grained personal access token covering the owner's repositories, with these permissions,
all read-only: Metadata, Contents, Issues, Pull requests, Actions, Commit statuses, Dependabot
alerts, Secret scanning alerts, Code scanning alerts and Administration, and the account
permission Plan.
Fine-grained tokens cannot read container packages, so those take an optional second, classic
token with only `read:packages` (`GITHUB_PACKAGES_TOKEN`).

```bash
docker compose exec github-dashboard python -m github_dashboard probe [REPO]
```

checks each endpoint the dashboard reads and names the permission behind any refusal.

## Instant updates with a webhook

The collector polls GitHub every 10 minutes. With a webhook, a GitHub App tells the dashboard the
moment something happens: it reads again what the event concerns within seconds, open pages
update at once, and polling slows to every 30 minutes as a safety net while deliveries keep
arriving.

The webhook has a port of its own, `WEBHOOK_PORT`, which serves only `POST /hooks/github`, so it
can be reachable from the internet while the rest of the dashboard is not. Each delivery must be
signed with `GITHUB_WEBHOOK_SECRET` (or `GITHUB_WEBHOOK_SECRET_FILE`); the app refuses to start
with the port set and no secret.

1. Make a secret, such as with `openssl rand -hex 32`, and set it with `WEBHOOK_PORT`, such as
   `8001`. Publish that port.
2. Make that port reachable from the internet over HTTPS, through a reverse proxy, a tunnel or a
   port forward, at an address such as `https://hooks.example.com`.
3. Create a GitHub App at <https://github.com/settings/apps/new> (or the organisation's settings):
   - **Webhook:** active, with the URL `https://hooks.example.com/hooks/github` and the secret.
   - **Repository permissions,** all read-only: Actions, Checks, Commit statuses, Contents,
     Dependabot alerts, Issues, Metadata and Pull requests.
   - **Events:** Check suite, Dependabot alert, Issues, Pull request, Pull request review, Push,
     Release, Repository, Status and Workflow run.
   - **Where it can be installed:** only on this account.

   It needs no private key: the dashboard never calls GitHub as the app, and the token keeps
   doing all the reading.
4. Install the app on all repositories. GitHub sends a `ping` at once, which the Settings page
   shows under Webhook.

## Developing

```bash
make lockfile   # once, after the template is copied: frontend/package-lock.json
make install    # the backend's virtualenv and the frontend's packages
make openapi    # once, then after changing the API: the schema and the interface's types
make check      # lint, the API contract, both suites and their coverage gates
make dev        # the stack with hot reload: the API on :8000, the interface on :5173
```

`make help` lists the rest.

| Path | What it holds |
|---|---|
| `backend/src/github_dashboard/` | settings, models, the API's routes, the collector (`collect/`) and the GitHub client (`github/`) |
| `backend/alembic/` | migrations, run by the container before it serves |
| `backend/tests/` | pytest, against a throwaway database per test |
| `frontend/src/` | the interface: `App.svelte`, `pages/`, `lib/` |
| `frontend/messages/en.json` | the interface's words |
| `frontend/icons/app-icon.svg` | the home-screen icon; `make app-icons` renders `frontend/public/icons/` |

## License

MIT
