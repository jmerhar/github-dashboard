# Changelog

## Unreleased

### Added

- The owner's open pull requests on others' repositories, on the Pull requests page and as
  findings when changes are requested or checks fail.
- Every page reads its data again each minute while in view, and when it comes back into view.
- The slowest jobs mark private repositories, whose minutes count against the allowance.
- Snooze, Acknowledge and Refresh now say what they do when hovered.
- Instant updates through a GitHub App's webhook, served on a port of its own
  (`WEBHOOK_PORT`, signed with `GITHUB_WEBHOOK_SECRET`): each delivery reads again what it
  concerns within seconds, and polling slows to every 30 minutes while deliveries arrive. The
  Settings page shows how they are arriving, and an urgent finding says when none have for a day.
- Open pages read their data again as soon as the collector stores something, through a stream of
  server-sent events.
- Scheduled workflows on the CI page: each one's last run, failures in a row, whether it is
  overdue and when it is next due.
- A rule for workflows whose own runs fail, which no other rule judged: scheduled jobs, releases,
  and pushes to a tag or a branch other than the default, such as a deploy branch. A warning on
  the first failure, urgent from two in a row, cleared by a successful run, a hand-started one
  included.
- Issues and release deliveries refresh the repositories.
- The log is also written to `./data/logs/github-dashboard.log`, so it survives the container
  being recreated: a new file each day or at 10 MB, compressed, kept a year within 100 MB.

### Changed

- The slowest jobs weigh each job's latest ten successful runs, however long ago, so a slow job
  that runs rarely still shows.
- On the Attention page, each finding's severity and category share its first column, the
  category as a quiet label, so the titles line up.
- jigkit 0.25.0 (Python); the npm package stays at 0.22.0 until the registry offers a newer one.

## 0.4.0 — 2026-12-07

### Added

- The month's Actions minutes on the CI page, read from GitHub's billing: private
  repositories' minutes counted as GitHub prices them, against the plan's allowance, with a
  forecast, storage and what is charged; and an Actions spend alert.
- Each finding is labelled by what it is about, and the Attention page filters by it.

### Changed

- The Pull requests page lists what needs the owner first, then what waits on something
  else, then what merges automatically, each with who opened it and why.
- Forks are shown or hidden from a "Show forks" switch in the header.
- The slowest jobs are the median of the last 14 days' successful runs, with three runs at
  least, and leave Dependabot's own jobs out, as do the runner minutes.
- A schedule counts as overdue only once its last time is a day past (a setting), since GitHub
  starts scheduled runs hours late when busy.
- Job timings are read newest first.

## 0.3.2 — 2026-12-07

### Changed

- Forks are hidden or shown from one switch in the account's menu, beside the theme, in place
  of a checkbox on each page.

### Fixed

- Hiding forks left them in the CI page's totals, chart, slowest jobs and runner minutes.

## 0.3.1 — 2026-12-07

### Added

- A "Hide forks" switch on the Attention, Repositories, Pull requests and CI pages, remembered
  on each browser.

### Fixed

- One repository or run GitHub failed to answer for stopped the whole workflows or runs job;
  the others are now read, and a run whose jobs keep failing is given up on after three tries.
- A new repository taking a deleted or renamed one's name stopped the repos job for good.
- A threshold left empty or set huge in the settings stopped every rule; numbers are now kept
  between 1 and 100,000.
- The collector-health rule counted from the last success, so a job that never succeeded never
  raised it and one failure of the hourly job did; it counts from the first failure.
- A repository's last Dependabot close was forgotten once it fell out of the search, raising a
  false pause warning; the latest known date is kept.
- The CI page failed around the hour after midnight for 30 days after a clock change.
- Sending a notification held the database locked, so writes in the interface could fail while
  it was slow.
- A frequent schedule (every few minutes) read as overdue between two reads of the runs.
- A run seen unfinished could stay so for good once newer runs moved the read window past it.
- A snoozed finding that grew more severe stayed hidden.
- The remembered answers for conditional reads grew without limit; a remembered list kept its
  next page; a timeout or a moved repository failed differently from other errors.
- The Repositories page's tiles counted archived repositories.

## 0.3.0 — 2026-12-07

### Added

- The CI page: each workflow's success rate, run times, queue time and latest runs over 30
  days, runs per day, the slowest jobs, runner minutes and what is running now.
- Collector jobs reading every repository's workflows (hourly, with their schedules) and runs
  (every ten minutes, with each completed run's jobs).
- Rules for a disabled workflow, a scheduled workflow that stopped running, CI getting slower,
  and CI that passes only on a re-run.

### Fixed

- A commit whose CI failed before starting (a startup failure, as during a GitHub Actions
  outage) showed as having no checks, since such a failure leaves none behind. A commit without
  a combined check state now takes it from its push and pull-request runs, on the
  Repositories and Pull requests pages and in the rules.

## 0.2.0 — 2026-12-07

### Added

- The Attention page, now the home page: findings from six rules (CI failing, collector health,
  Dependabot's pause clock, Dependabot pull requests left open, pull requests waiting, idle
  repositories), each to snooze or acknowledge, with a count in the navigation.
- Notifications to `NOTIFY_URL`: urgent findings as they appear, and a daily digest.
- The Pull requests page: every open pull request by who it waits on.
- Thresholds of every kind in the settings: numbers, text and yes-or-no.

### Changed

- An error page GitHub answers with (a gateway timeout) is reported by its status, not its HTML.

## 0.1.4 — 2026-12-07

### Changed

- The owl rises from the bottom of its disc, with a bigger head and larger eyes, so it reads at
  small sizes.

## 0.1.3 — 2026-12-07

### Changed

- The icon is an owl cut out of a disc, dark on light pages and light on dark ones, in the
  browser's tab and, larger and without a tile, beside the app's name in the header.

## 0.1.2 — 2026-12-07

### Changed

- Colours after GitHub's own, in both themes, and a new icon, also shown beside the app's name
  in the header.

### Fixed

- A release tag's label is as wide as the tag, not the whole column.

## 0.1.1 — 2026-12-07

### Added

- Each repository's open issue count. The token needs the Issues permission (read-only), which
  `probe` now checks.

### Changed

- Neater pages: summary tiles above the repositories, left-aligned tables with row lines, one
  line per repository with its description shortened, and the collector's facts as tiles with
  each job's state.

## 0.1.0 — 2026-12-07

### Added

- Logging in with a password or a passkey, first-run setup, and an account page with the
  theme, password, passkeys and a test notification.
- A collector that polls GitHub in the background: every repository of `GITHUB_OWNER` with its
  default branch's checks, its open pull requests and its latest release.
- The Repositories page: CI state, open pull requests by who opened them, the last push, the
  date GitHub pauses Dependabot alerts, and the latest release, with filters, search and sorting.
- The Settings page: the collector's jobs, the rate limit left, the token's expiry, a refresh
  button, and a switch for each feature; a page switched off also stops the polling behind it.
- `python -m github_dashboard probe`, which checks what the configured tokens can read.
- A push-monitor heartbeat after each successful round, and a nightly copy of the database.
