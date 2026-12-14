# Workflow

How to run, build, and check pigify. See `CONVENTIONS.md` for the rules
and `TESTS.md` for the test layout.

## Local development (no Docker)

Two processes; Vite proxies `/api` to the backend so there's no CORS.

```bash
# Backend (terminal 1) — http://127.0.0.1:8000
cd backend
poetry install
poetry run uvicorn app.main:app --reload

# Frontend (terminal 2) — http://127.0.0.1:5000
cd frontend
npm install
npm run dev
```

The Spotify client ID + secret are secret files
(`docker/secrets/spotify_client_{id,secret}.txt`), read via the `*_FILE`
pointers; for local uvicorn, point `SPOTIFY_CLIENT_ID_FILE` /
`SPOTIFY_CLIENT_SECRET_FILE` (and optionally `LASTFM_*_FILE`) at them in
`backend/.env`. Note: local non-Docker dev is plain HTTP; Spotify OAuth
needs HTTPS, so for the real OAuth flow use the Docker stack below (or
front the dev server with your own TLS).

### Skipping login while iterating (dev auth bypass)

Logging in every time you want to check something locally gets old. Set
`DEV_AUTH_BYPASS=true` in `backend/.env` to land logged-in automatically —
the frontend's mount-time auth check seeds the session with no OAuth
round-trip. Two modes:

- **Placeholder (default):** a UI-only synthetic user (`DEV_SPOTIFY_ID`).
  The app chrome loads; Spotify-backed panels are empty — good for layout
  and component work.
- **Real data:** also set `DEV_SPOTIFY_REFRESH_TOKEN`. To get it: with the
  bypass off, log in once normally (the Docker HTTPS stack), then hit
  `GET /api/auth/dev/refresh-token` (a dev-only endpoint — 404 in any other
  environment) and copy the value into `backend/.env`. The bypass mints a
  fresh access token from it on each load, so you see your real playlists.
  Treat the refresh token like a password; never commit it.

This is **development-only and fail-closed**: the backend refuses to boot if
`DEV_AUTH_BYPASS` is true with `ENVIRONMENT` set to anything but
`development`, so it can never weaken a real deployment. To go back to the
normal login flow, set `DEV_AUTH_BYPASS=false`.

## Full stack in Docker (HTTPS)

```bash
./scripts/setup-ssl.sh                 # generate local mkcert certs -> docker/certs/
cp .env.example .env                   # then fill SPOTIFY_REDIRECT_URI, allowlist, etc.
printf '%s' "<client-id>"     > docker/secrets/spotify_client_id.txt
printf '%s' "<client-secret>" > docker/secrets/spotify_client_secret.txt
printf '%s' "<random-strong-key>" > docker/secrets/secret_key.txt
# Optional Last.fm (set LASTFM_*_FILE in .env to use these):
#   printf '%s' "<lastfm-key>"    > docker/secrets/lastfm_api_key.txt
#   printf '%s' "<lastfm-secret>" > docker/secrets/lastfm_shared_secret.txt
docker compose up --build              # root .env sets COMPOSE_FILE=docker/...
```

- Frontend (HTTPS, the app): <https://127.0.0.1:8080>
- Backend (direct, debugging only): <http://127.0.0.1:8000>
- Set the Spotify app redirect URI to
  `https://127.0.0.1:8080/api/auth/spotify/callback`.

Persistent data lives in the `pigify-data` named volume (not a host bind
mount — see `CONVENTIONS.md` for why).

### Dogfood the Docker stack at the end of each change

At the **end of each feature or bug fix**, rebuild and bring the stack up so
Docker (and running-under-Docker) issues surface *immediately* rather than at
deploy time:

```bash
docker compose up -d --build       # rebuild images, recreate changed containers
```

Then smoke-check the running stack: backend `/health`, the frontend over
HTTPS, and — for a change that touched headers/markup — the served CSP header.
The cost is a slower per-change cycle (an image rebuild instead of the
direct-process dev loop above); the payoff is catching container breakage at
the moment it's introduced. **During rapid iteration, switch back to the
no-Docker loop** ("Local development" above) and dogfood again once the change
settles.

## Checks (run before a PR)

Backend (from `backend/`):

```bash
poetry run ruff format --check app tests
poetry run ruff check app tests
poetry run pyright app
poetry run pytest
```

Frontend (from `frontend/`):

```bash
npm run check        # biome (lint + format)
npm run typecheck    # tsc --noEmit
npm test             # vitest
npm run build        # production build
```

## Merge-time finalization

<!-- merge-finalization: enforce — this repo opts in to the global PreToolUse
     hook (the merge-finalization hook), which hard-blocks a
     `gh pr merge` while completed `[x]` items remain in TODO.md / ROADMAP.md
     (i.e. this prune step was skipped). -->

Pruning completed `[x]` items from `TODO.md` and `docs/ROADMAP.md`, and
when to do it, is the **push-pr** skill's finalization step.

**The generated changelog needs nothing at merge time.** The "What's new"
changelog (`frontend/src/data/changelog.ts`) is generated from git history
and `frontend/src/data/changelog.manual.json` whenever the frontend runs:
the `predev`, `prebuild`, `pretypecheck` and `pretest` hooks write it. It
is ignored by git and never committed, because a copy regenerated on a
branch names that branch's commits, which the squash merge replaces. The
image build has no git history, so the released image lists the manual
entries only.

**Until a hook has written it once, a bare `npx tsc` or `npx vitest`
fails.** In a fresh checkout or worktree `src/data/changelog.ts` does not
exist: `tsc` reports `Cannot find module '../data/changelog'` and vitest
fails the test files that import it. Run one of the npm scripts above, or
`npm run generate:changelog`, before calling either tool directly.

## Pre-commit

Check-only hooks run on `git commit` (`.pre-commit-config.yaml`); the
auto-fixers live in `.pre-commit-config-fix.yaml` and are **not** installed
on commit. Run the two in the order the pre-commit rule gives.

**Hook repositories are pinned by commit, not by tag.** Each `rev:` in
both files is a full commit SHA with its tag in a trailing
`# frozen: <tag>` comment. Update them with
`pre-commit autoupdate --freeze` (once per file, `--config` naming the
fix file the second time) so the pin stays a SHA.

**A new worktree needs its dependencies before the first run.** The
backend and frontend hooks call the project's own tools, so run
`poetry install` in `backend/` and `npm ci` in `frontend/` first. Without
them, `pre-commit run` fails in a way that reads like a broken change:
pyright reports `Import "fastapi" could not be resolved`, pytest stops on
`ModuleNotFoundError: No module named 'fastapi'` while loading the
conftest, and the biome, tsc and vitest hooks stop on `not found`.

## Migrations

Migrations apply automatically on backend startup. Manual control:

```bash
cd backend
poetry run python -m app.db.cli upgrade            # system + every user
poetry run python -m app.db.cli upgrade-system
poetry run python -m app.db.cli upgrade-user <spotify_id>
# Author a new revision (run from backend/):
poetry run alembic -c migrations/system/alembic.ini revision -m "msg"
poetry run alembic -c migrations/user/alembic.ini revision -m "msg"
```

**A hand-run against the system configuration acts on the real system
DB.** `alembic -c migrations/system/alembic.ini <command>` resolves its
target the way the app does: `SYSTEM_DATABASE_URL` when set, otherwise
`pigify.db` under `DATA_DIR` (by default `docker/data/` in the checkout,
where local non-Docker development keeps its data). So a hand-run
`downgrade` there changes real data; back the file up first. The user
configuration has no default target and refuses to run without
`-x url=<database url>`.

## Branching & commits

Branches take the form the worktree tooling generates,
`<type>/<issue#>-<words>`; conventional commits; end AI-authored commits
and pull requests with the
`Co-Authored-By: AI Agent <noreply@harleypig.com>` trailer. Never push to
the default branch directly. This repository opts in to the autonomous
resolve-task setting, so a trivial or small item proceeds without the ask
once that skill's guardrails hold, and to the auto-merge sentinel, so a
pull request merges once its CI is green.

A pull request here carries one unit of work, which may be a group of
related issues: one unit of work → one PR. An issue sweep therefore builds
the groups it forms without asking on each run. What does not change:

- Each member of a group still has to pass every check on its own.
- Anything irreversible still stops and asks.
- A change that stands alone is still its own pull request.

An issue sweep also takes Dependabot's open pull requests without asking.
Grouped minor and patch updates that pass every check are merged. A major
update is taken one at a time, after its release notes have been read.
Small breakage is fixed in the same pull request; anything bigger stays
open with a note saying what is in the way. The three limits above hold
for these pull requests too, so a Dependabot update that would do anything
irreversible still stops and asks.
