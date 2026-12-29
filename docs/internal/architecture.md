# Architecture

Evlet is an implemented foundation, not a production business application framework. This page
records how the framework is put together and why. [Package layers](package-layers.md) lists the
modules and the import rule between them.

## Data flow

`Model` definitions → `Registry` → `Database` → `Application` → JSON API → Evlet UI
(generated screens from `/api/schema` and the record routes).

`evlet/routing.py` resolves frontends, hosts and reserved paths into the frozen route table each
instance builds at start-up ([routing](../concepts/routing.md)). `evlet/ui/routes.py` owns the UI
HTTP routes and browser fallbacks through that table; `evlet/ui/metadata.py` owns model screen
metadata. The record routes are in the [HTTP API](../reference/http-api.md).

## Dependencies and their purpose

The model, persistence and ASGI APIs use the standard library.
The integrated CLI installs Uvicorn so `pip install evlet` can immediately serve
an instance, and packaging to validate Python requirement and version standards.
These avoid a custom HTTP server or an incomplete dependency parser.
`cryptography` (44.0.1 or later, below 52; locked at 50.0.2) seals secrets at rest with
AES-GCM: two-step sign-in secrets, backup codes, and connector passwords and API keys for
other services. The server must read them back (a TOTP secret is needed to check a
code), so they can't be hashed, and the standard library has no authenticated cipher. It is
the maintained, audited library for this in Python; its wheels bring cffi and pycparser.
44.0.1 is the first release with the OpenSSL fix for CVE-2024-12797. Only `evlet/secrets.py`
imports it, and only when a secret is sealed or opened. The `dev`
extra adds pytest (tests) and build (distribution checks).
setuptools is the packaging build backend. `requirements-dev.lock` pins the
resolved Python setup dependencies and their transitive dependencies with hashes.

The browser interface is Evlet's own UI framework (`frontend/src/evlet/`, see
[UI framework](../reference/ui-framework.md)). It has no runtime dependencies: the production
bundle contains only first-party code. Development uses four packages: Vite (dev
server and production build), TypeScript (type checks), Vitest (tests) and jsdom (the
DOM for tests and `npm run bench:ui`). `package-lock.json` pins the
complete tree.

## Design decisions

### Core and storage

- **A dependency-free Python core.** Small field descriptors and a metaclass collect model fields;
  an explicit `Registry` owns each application's models. There is no global registry, ORM, dynamic
  code loading or implicit endpoint exposure. Defaults and validation run on the server.
- **SQLite with an explicit transaction API.** `Database` owns configuration and opens short-lived
  connections. Foreign keys are on for every connection, and WAL is enabled at initialization.
  Write transactions take their SQLite write lock before reading, so concurrent updates do not
  overwrite unrelated fields. Partial updates validate the merged record. Deletion uses
  foreign-key restrictions. Other databases sit behind one boundary
  ([database adapters](../operations/database-adapters.md)).
- **Queries are bounded.** Checked model paths and a fixed operator set compile to parameterized
  SQL. Link traversal uses correlated subqueries, at most three hops. Ordering uses the record id
  as a tie-breaker. There is no arbitrary SQL input over HTTP.
- **Explicit migrations.** Applications declare their migration history on `Database`; a fresh
  start records it as the baseline in the same transaction. A pending batch and its history commit
  together only after validation, and checksums reject edited history and unsupported model
  changes ([migrations](../reference/migrations.md)).
- **Portable ASGI.** The core implements HTTP and lifespan directly; Uvicorn is only the server the
  CLI starts. Database work runs in a thread so SQLite waits do not block the event loop. JSON
  bodies and pages are bounded.

### Screens

`Registry.ui_schema()` compiles labels, views, field controls and defaults. It is separate from
`Registry.schema()`, so presentation changes do not affect database snapshots or migration history.
`Model.Meta` and field display options stay Python-owned and name no browser component. Forms omit
untouched defaults on create and send only changed values on edit. Callable defaults run only on
the server. Read-only fields reject HTTP writes; hidden fields change presentation, not access.

### Accounts and permissions

Local accounts and revocable sessions use reserved SQLite tables; passwords use standard-library
scrypt. Host, Origin, a custom request header, session CSRF tokens and cookie attributes protect
browser requests. `Policy` rules enforce model, field and row access, and permissions filter
records and counts on the server. Python sessions and action handlers are trusted code.
Attachments are private and share the record's transaction and storage boundary.

### Tenants

An operator-managed SQLite catalog maps verified hostnames to tenant contexts. The ASGI router
resolves the Host before any database access and hands over an application with its own accounts,
sessions, database and file directory. Forwarded host headers never select a tenant
([tenants on one server](../operations/tenancy.md)).

### Jobs and events

The optional queue shares the application's SQLite transaction boundary: an enqueue commits with
the business change. Random claim leases fence stale workers, and a task's writes commit with its
completion and an event. Accounts and target permissions are checked again when a job runs. This
is not a distributed job system; external side effects need their own idempotency. Record events
are kept in SQLite with opaque replay cursors and current permission filtering. The event log is a
hint, not a record store or an audit log ([background jobs](../guides/jobs.md),
[live updates](../guides/live-updates.md)).

### Discovery, MCP and tools

Discovery derives from the permission-filtered UI contract. The MCP connector authenticates
through one application session and forwards tools to the existing HTTP routes, so the backend
stays the authority for tenant, model, field, row, action and job access. Reads are the default;
an operator enables writes. The Tool Engine dispatches each tool as an in-process call to an
existing route as the person, so there is no second permission system
([the Tool Engine](../reference/tools.md), [Eva](../guides/eva.md)).

### Ledger models

`Meta.ledger = True` is a storage mode of `Model`, not a second persistence API
([ledger models](../concepts/ledger-models.md)). The framework adds no finance or stock concepts;
balancing, reversals and cache rebuilds are app code.

### Deferred work

WebSockets, arbitrary schema conversions, parallel write scheduling and production-target
validation are later work.

## Owner decisions

These decisions by the project owner still shape the code:

1. **No formulas in models (December 2026, 0.7).** Values are worked out in `derive()` on the server, as plain Python.
   What stays of the expression language is [conditions](../reference/conditions.md) on moves, actions and measures.
2. **Auto-rounding.** What `derive()` assigns is quantized to its field's scale, or its currency's places, with that field's
   `rounding`: `"half_up"` by default for Currency, `"half_even"` for Decimal. Range errors stay errors.
3. **The browser renders generated screens only.** The interface keeps login, Docs, the shell and
   the generated model screens. It does not render the Projects demo, Python pages or native panels;
   the Python page API was removed in 0.4.
4. **Model-only apps.** Core apps should need only models. `examples/testcrm/` is the test app
   ([testCRM](testcrm.md)).

## UI contracts

Browser code lives in `frontend/`. Model screen metadata and browser routes live in
`evlet/ui/`. `Application` delegates browser routes through one dispatch hook; record
operations, authentication, permissions, storage and jobs remain with their existing
services.

Recorded contracts, each compared with fresh authenticated ASGI responses by
`tests/web/test_recorded_contracts.py`:

- `frontend/src/evlet/tests/api-fixture.json` and `screens-fixture.json`: the responses
  the browser tests replay (generator `scripts/generate_ui_framework_fixtures.py`).
- `tests/fixtures/ui-fixture.json`: the Playground's model schema.
- `tests/fixtures/record-fixture.json`: a paginated record list, a record with child
  rows, and an event page. Only the opaque random cursor value is normalized.

The generators run the actual authenticated routes against a temporary SQLite
database. For an intentional contract change, run from the repository root:

```sh
.venv/bin/python -m scripts.generate_ui_framework_fixtures
.venv/bin/python -m scripts.generate_ui_fixtures
.venv/bin/python -m pytest tests/web/test_recorded_contracts.py tests/web/test_static_serving.py
npm --prefix frontend test
```

Review the fixture diff before accepting it. A failed comparison should not be
fixed by silently regenerating a contract the other side cannot consume.

For features that span both sides, agree the response shape and fixture first,
then implement and test both producers and consumers.

Run backend tests, frontend tests and type checks, the production build and the
isolated wheel check before shipping. Browser tests use a disposable database;
preserve the user's working database, accounts, attachments and migration history.

## Lifecycle core

The lifecycle commands are thin wrappers over `evlet/cli/core.py`, so a caller without a terminal (such as the
project endpoint) runs the same code as the CLI. The module is internal: it is not exported from `evlet` and may
change within 0.5.x. Every function takes the project root first and returns an `Outcome`; none reads stdin or
writes stdout.

| Function | Command |
| --- | --- |
| `install_app(root, instance, app, *, trust, confirm, hosts='offer', ask, out)` | `evlet install` (`hosts`: `'offer'`, `'take'` for `--yes`, `'skip'` for `--no-host`) |
| `migrate(root, instance, *, trust, confirm, allow_destructive, allow_maintenance, out)` | `evlet migrate` |
| `migration_plan(root, instance, *, trust, confirm, out)` | `evlet migrate --plan` |
| `make_migration(root, app, instance, *, name, trust, confirm, out)` | `evlet makemigration` |
| `backup_create(root, instance, *, to, with_files, out)` | `evlet backup` |
| `backup_list(root, instance, *, out)` | the sets in `data/backups`, newest first |
| `backup_restore(root, instance, source, *, yes, confirm, out)` | `evlet restore` |
| `restart_instance(root, instance, *, service, check_only, yes, confirm, timeout, capture, out)` | `evlet restart` |
| `upgrade_evlet(root, instance, *, to, service, yes, confirm, all_instances, capture, out, supervised)` | `evlet upgrade` (`supervised`: the project endpoint stopped the instances and starts them, so no systemd unit is used) |
| `host_add`, `host_remove`, `host_list`, `host_check` | `evlet host add`, `remove`, `list`; `host_check` checks a host and its DNS and writes nothing |
| `app_create`, `app_fetch`, `build`, `instance_create` | `evlet app NAME`, `evlet app --get`, `evlet build`, `evlet instance NAME` |
| `app_update_plan(root, instance, app, ref, *, trust, confirm, out)` | the new commits of an app fetched from Git and the migration plan on them |
| `app_update(root, instance, app, ref, *, trust, confirm, stop, start, healthy, out)` | plan, back up, stop, migrate, start, health check; the previous commit and the backup come back on a failure |
| `instance_archive(root, name, *, yes, confirm, by, reason, apply, run, out)` | `evlet instance --archive` and the project tool `instance_archive`: a final backup, then the stopped instance's folder moves to the archive root (`evlet/cli/archives.py`, [Archives](../operations/archives.md)); `value` is the `Archive` |
| `instance_unarchive(root, archive, *, name, out)` | the project tool `instance_unarchive`: an instance archived from this project comes back, under its old name or `name` |
| `tests_run(root, target='', *, seconds=300, out)` | the project tool `tests_run`: pytest in the project's `.venv` on `apps/` or `apps/<target>`, stopped after `seconds`; `ok` when it passed, `value` its exit code |

`Outcome(ok, steps, messages, backup, before, after, value)` is a frozen dataclass. `messages` are the lines the
command prints, in order; `out(line)`, when given, receives each one as it happens, which is how the CLI prints
(`out=print`). `steps` are the stages it completed: the commands it ran (`sudo systemctl restart evlet-acme`) or
names such as `backup`, `migrations`, `framework`, `restore` and `host <name>`. `backup` is the main file of a
backup it wrote, `before` and `after` the instance's `apps.lock` state around the change, and `value` the
function's own result (the written paths, the plan, the manifest).

Confirmation is an argument. `yes=True` (or `trust=True` for app source) goes ahead; otherwise `confirm(question)`
must return true, and without `confirm` the function refuses as the CLI does without a terminal. An error that
stops a command is raised, the same exception and message the CLI prints; a command that ran but did not go ahead
(a failed restart check, a declined or failed upgrade) returns `ok=False`. A declined `upgrade_evlet` is a plan
only: it stages the release and plans every instance, and `messages` hold the plans. `capture=True`, the default,
captures the output of `systemctl`, `pip` and the evlet subprocesses into `messages`; the CLI passes `False`
so they write to the terminal.

The instance lock still applies. `migrate`, `install_app` and `backup_restore` need the instance stopped (they
take its exclusive lock); `upgrade_evlet` stops and restarts the services itself; `backup_create`,
`migration_plan` and the restart checks take the shared lock a running server holds. `host_add` and `host_remove`
with `apply=True` run `sudo` steps, which ask for a password in a terminal.

When the project has an endpoint, each of these functions that changes something appends to its operation log as it
starts and ends ([project endpoint](../operations/project-endpoint.md#the-operation-log)); `backup_list`, `migration_plan`,
`host_list` and `host_check` only read and are not logged.

