# Tests

Test layout and policy for pigify. See the testing rule for the
cross-language conventions.

## Backend (pytest)

- Location: `backend/tests/`. Existing suites are `unittest`-style
  (`unittest.TestCase` / `IsolatedAsyncioTestCase`) discovered and run by
  pytest. New tests may use plain pytest functions (`asyncio_mode =
  "auto"` is set).
- Run from `backend/`:

  ```bash
  poetry run pytest
  poetry run pytest tests/test_reorder.py     # single file
  ```

- Suites cover the API routes, auth, services, repositories, migrations
  and the DB CLI, one `test_<area>.py` per area. The test bar is the
  testing rule's.
- Each test isolates its own SQLite DB(s) under a temp `DATA_DIR`; do not
  rely on the dev `pigify.db`.

## Frontend (Vitest)

- Co-locate tests as `<name>.test.ts` next to the source. Run from
  `frontend/`:

  ```bash
  npm test                    # vitest run
  npm run test:watch
  ```

- Environment is `node` by default, for the pure-logic `*.test.ts` files.
  Component tests are `*.test.tsx` and opt into `jsdom` with a
  `// @vitest-environment jsdom` docblock (`frontend/vitest.config.ts`).
- Suites cover the components (React Testing Library), the co-located
  `*.helpers.ts` modules, `src/lib/`, and `src/services/` (the sort engine
  and the API client).

## Coverage policy

No threshold: per the testing rule, coverage is read, never gated. The
backend measures it on request with `poetry run pytest --cov` (pytest-cov,
configured under `[tool.coverage.run]` in `backend/pyproject.toml`). The
frontend has no coverage provider installed, and CI measures neither.

## UI/UX, accessibility, end-to-end

- No automated a11y or Playwright e2e suite yet (status **Off/Planned** in
  `CONVENTIONS.md`). Exercise the critical flows manually — Spotify login,
  playlist browse + playback, favorites sync, a recipe run — when changing
  those areas. Biome's a11y rules cover part of the static a11y surface.

## Where specifics live

- Cross-language structure → the testing rule.
- Per-runner details → the Python rule (pytest) and the Vitest rule.
- QA pipeline that runs these → the QA rule + the QA table in
  `CONVENTIONS.md`.
