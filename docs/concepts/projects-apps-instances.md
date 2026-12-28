# Projects, apps and instances

Evlet separates the code of an application from the sites that run it.

- A **project** is a folder made by `evlet setup`. It holds `apps/`, `instances/` and a
  project-local Python environment.
- An **app** is a Python package in `apps/NAME/`. It holds models, reports, services,
  workspaces and migrations: reusable code, no data. `evlet app NAME` creates one, and
  [the app layout](../reference/app-layout.md) lists what Evlet finds in it.
- An **instance** is one site in `instances/NAME/`: its own SQLite database, accounts,
  private files and `config.py`. `evlet instance NAME` creates one and `evlet serve NAME`
  serves it. The same app can be installed on several instances. An instance can also hold
  [custom apps](../guides/custom-apps.md) of its own, in `instances/NAME/custom_apps/`.

A project with an endpoint, and a server with an agent, add levels that operate the instances and the projects;
[Agent, project and instance](levels.md) describes the three levels.

Installing an app on an instance (`evlet install APP --instance NAME`) asks whether you
trust the app, because app code runs on your computer. It creates the app's tables and
records the app version in `instances/NAME/apps.lock`. Later model changes need an
explicit migration ([migrations](../reference/migrations.md)).

## Which object do I use?

The CLI builds these objects for you. Use them directly when you serve Evlet from your own
Python code.

| Object | What it is |
| --- | --- |
| `Application` | The ASGI app object you build in Python from a `Database`, usually with `LocalAuth`. |
| `DevApp` | A shortcut `Application` with local defaults for a quick start. It creates `.data/NAME.sqlite3` and loopback-only `LocalAuth` unless you pass your own. |
| `Registry` | Your models. Pass it to `Database`; there is no global registry. |
| `AppDefinition` | The registration object in `hooks.py` for the nested app layout (`evlet app NAME --legacy`). Flat apps are discovered without it. |
| `Instance` | One instance's settings, declared in `instances/NAME/config.py` ([instance configuration](../reference/instance-config.md)). |
| `DevSignIn` | Development only: wraps an `Application` so it serves one-time sign-in links at `/_dev/signin` to loopback clients. `evlet dev` and `evlet playground` use it; never wrap an application you serve. See [development sign-in links](../reference/cli.md#development-sign-in-links). |
| `Tenant`, `TenantRegistry`, `TenantApplication` | Host-routed serving of several customers from Python. `TenantRegistry` is the catalog, `Tenant` is one customer in it, and `TenantApplication` picks the tenant from the Host header and builds its own `Application` ([tenants on one server](../operations/tenancy.md)). |

## How the CLI composes them

The CLI composes the same public objects: `Application`, `Registry`, `Policy`, migrations,
jobs and the UI. An instance's `config.py` selects its isolated SQLite file and local storage.
Fetching an app from Git only inspects it; a trusted installation stages the database changes
and then publishes the instance's app lock, with a journal so an interrupted install can be
recovered. See [the CLI](../reference/cli.md) for the commands.
