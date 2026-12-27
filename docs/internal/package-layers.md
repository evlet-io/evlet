# Package layers

The modules in `evlet/` form eight layers, lowest first. A module imports only from its own
layer or a layer below it. `tests/guards/test_layers.py` holds the map and fails on an import that
points upward; every module must be in the map.

| # | Layer | Purpose | Modules |
|---|---|---|---|
| 1 | `core` | Pure definitions | adapter, qb, identity, fields, models, declarations, expressions, calc, reactivity, currencies, richtext, naming, indexes, query, audit, sections, periods, templates, model_keyed |
| 2 | `access` | Who may do what | auth, permissions |
| 3 | `data` | SQL, files, migrations | database, sqlite, migrations, ledger, writes, storage, object_storage, secrets, sequences, images |
| 4 | `engine` | Document behaviour | documents, statemanager, guards, activity, measures, unsaved, mentions, meaning, prompts |
| 5 | `web` | HTTP application and routes | app, runtime, oidc, routing, business, forms, workspaces, services, events, jobs, framework, devlink, discovery, search, imports, hosts, sites, site_pages |
| 6 | `admin` | Controls and settings | controls, controls_export, controls_system, customization, settings, printing, manage |
| 7 | `ai` | Eva, MCP, tools | eva, tools, app_tools, mcp, connector, connectors, assistants, mailboxes |
| 8 | `site` | Sites, apps, deployment, app tests | instances, packages, builds, deployment, tenancy, serverless, testing |

The state manager's declarations (`State`, `State.Step`, `State.Move`, `State.Level`, `State.Remark`) live in
`evlet/declarations.py` in core, so models and sequences import them downward; `evlet/statemanager.py` (engine)
runs them and re-exports them.

`evlet/ui/`, `evlet/cli/` and `evlet/resources/` sit above all eight layers. A module-level
import of another layered module never points upward. Some function-level imports still do; `ALLOWED_UPWARD` in the test
lists each one as `(importing module, imported module)`, and the list only shrinks: the test fails
when an entry no longer occurs. Remove an upward import by moving the code to the layer that owns
its data, passing a value in, or letting the higher module register itself with the lower one.

An import of `evlet.ui.*` or `evlet.cli.*` from a layered module also points upward. The test names
these imports by package and module (`ui.metadata`, `cli.project`) and `ALLOWED_TOP` lists the ones
that exist today, at module or function level; it only shrinks the same way. Most reach the
model-screen schema compiler in `evlet/ui/metadata.py` and `evlet/ui/scripts.py`, or the generic
helpers in `evlet/cli/project.py`.

The lifecycle work of the CLI (install, migrate, back up, restore, restart, upgrade, hosts) lives in
`evlet/cli/core.py`, which takes confirmation as an argument and returns an `Outcome` instead of printing; the
commands in `evlet/cli/commands/` print it and keep their prompts ([Lifecycle core](architecture.md#lifecycle-core)). Code that
needs the same lifecycle steps calls that module from `evlet/cli/`, above the layers. The project endpoint
([The project endpoint](../operations/project-endpoint.md)) is such code: `evlet/cli/endpoint.py` builds an `Application` over
project.db, `evlet/cli/project_tools.py` holds its services, `evlet/cli/supervisor.py` runs the instances and
`evlet/cli/oplog.py` the operation log the core's functions append to. `evlet/cli/operating.py` holds what the
endpoint shares with the server agent ([Agent, project and instance](../concepts/levels.md)): the Application over a
credentials-and-log database, the one running operation and the loopback control channel; `ProcessSupervisor` in
`supervisor.py` and `Log` in `oplog.py` are the shared parts of those two modules. `evlet/cli/project_files.py` is what the
develop tools may read and write, and `evlet/cli/channel.py` the endpoint's side of the management channel, whose
instance side is `evlet/manage.py` in the admin layer (it reads Controls, settings, hosts and sites, never records).

Building a model class or a `Registry` runs steps that belong to higher layers (ledger options,
state manager hooks, rule guards, sequences, measures, activities, API access). `evlet/models.py`
names them as the fields of `BuildSteps`, in the order they run, and calls them through `models.STEPS`;
`evlet/__init__.py`, which sits above every layer and runs before any submodule import completes, imports the
owning modules and sets `models.STEPS` to their functions before any model class exists. Optional
subsystems that supply no build step load on first public-export access; `__all__`,
`dir(evlet)` and the original exported objects remain stable.

