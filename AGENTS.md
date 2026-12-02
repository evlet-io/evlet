# Working on Evlet

Read `docs/internal/specification.md`, `docs/internal/architecture.md` and `docs/reference/api-stability.md`
before changing the public API.
The browser interface is Evlet's own UI framework (`frontend/src/evlet/`); SolidJS,
the Vue harness, the Projects demo and the Python page renderer were removed from it,
and 0.4 removed the Python page API (`/api/ui`) and native panels. Preserve the completed
backend milestones. Keep login, generated model screens and Docs
working: sign-in lands on the first list, and Docs stays reachable after sign-in. Read `docs/concepts/generated-ui.md`, `docs/reference/ui-routes.md`, `docs/reference/ui-framework.md` and `docs/concepts/routing.md` for
the routes, the public UI API and its boundaries. Read
`docs/concepts/permissions.md`, `docs/concepts/accounts-and-sessions.md`, `docs/concepts/calculations.md`, `docs/operations/tenancy.md`,
`docs/guides/jobs.md`, `docs/guides/mcp-clients.md`, `docs/reference/tools.md`, `docs/guides/eva.md`, and `docs/guides/printing.md` for public APIs and permission
boundaries. Read `docs/operations/database-adapters.md`, `docs/operations/performance.md`, and
`docs/operations/production.md` for the database adapter boundary, limits and validation. Connector writes must use the existing
authenticated HTTP routes;
never bypass account, tenant, row, field, or action checks.

- Use Python 3.12+ and Node 24. Python definitions are authoritative; frontend
  components consume a neutral schema and never appear in Python model definitions.
- Prefer the standard library. Justify every dependency. No mandatory Redis,
  Docker, external database, ORM, or background worker.
- Place every new module in a package layer (`docs/internal/package-layers.md`, `tests/guards/test_layers.py`);
  never import from a higher layer.
- Keep public APIs explicit, small, and readable. Use snake_case in Python,
  PascalCase for model and UI component names. Do not create unused modules.
- `evlet/` contains the framework; `examples/playground/` is a consumer using only
  public exports; `frontend/` is the browser interface built on Evlet's own UI framework, with
  no runtime dependencies; `tests/` covers the
  core, SQLite integration, and ASGI interface.
- New framework code reads and writes the database through the query builder (`evlet/qb.py`,
  `connection.run(...)`) and the connection's schema methods, never raw SQL text. SQL lives only
  in the dialect (`evlet/sqlite.py`, `evlet/writes.py`, `Database` in `evlet/database.py`), and
  no module outside it may ask which database it runs on. `tests/guards/test_query_builder_boundary.py`
  fails on SQL text outside the dialect; a condition the builder cannot express is a missing builder
  function, added to `qb.py` and the dialect with a conformance test.
- Parameterize SQL values and validate SQL identifiers. Validate on the backend.
  Preserve transaction boundaries, exact currency values, and foreign keys.
- Keep the Playground authenticated and development servers on loopback. Backend
  permission checks cover all HTTP surfaces. Python sessions and action handlers
  are trusted code. Do not describe the application as production ready.
- Add meaningful tests for features and regressions. Run `.venv/bin/python -m
  pytest`, then `npm test` and `npm run build` in `frontend/`. Verify package build
  and installation when changing packaging. Never substitute mocks for SQLite.
- Update documentation and demonstrate applicable public APIs in the Playground.
  A feature is done only when its tests and all existing tests pass.
- Versions follow `docs/reference/api-stability.md` (Version plan): stay on 0.5.x patch releases;
  1.0 comes with the first real users. Never bump the minor or major version on your own.
- **Feature freeze (0.5).** Evlet is frozen from 0.5.0. Releases are fixes, polish, performance
  and docs only: add no new feature areas. Do not change the public API (the snapshot in
  `tests/fixtures/public-api.json`: exports, signatures, `evlet` commands, migration operations)
  without the owner's approval; it changes only for a fix, or for a gap an app is actually
  blocked on.
- Work on feature branches and prepare PRs; never merge automatically or push
  experimental implementation into `main`.
- Cloud tasks are already isolated. Use the existing checkout; create no Git
  worktree unless explicitly requested by the user.

See the README for complete installation, startup, and smoke-check commands.
