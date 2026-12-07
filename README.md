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

- **Repositories:** every repository of the owner with its default branch's combined check
  state, open pull requests (Dependabot's, the owner's, everyone else's), open issues, last
  push, the date GitHub pauses Dependabot alerts (a year after the last push), and the latest
  release.
- **Settings:** each collector job's last run and error, the rate limit left, the token's expiry,
  and a switch for every feature. A page switched off disappears and its polling stops.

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
