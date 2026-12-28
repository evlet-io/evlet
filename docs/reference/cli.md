# CLI

The installed Python package contains the CLI, browser UI, Playground, templates
and documentation. Python 3.12 or later is required. Creating, building and serving apps
needs no Node.js, Vite, separate frontend server or framework checkout.

For a step-by-step walkthrough, read [Your first site](../start/first-site.md).
See [What you can customize](../guides/customize-an-app.md) and [Upgrade or retire an app](../guides/upgrade-an-app.md) next.

## First project

```sh
python -m pip install evlet
evlet setup myproject
cd myproject
evlet app notes
evlet instance acme
evlet install notes --instance acme
evlet serve acme
```

Installation asks whether you trust the selected Python apps. In automation,
review their source first and pass `--trust`. App dependencies are included in
that confirmation. When an app declares background work in `services/` (module-level `Task` and
`Schedule` objects, see [Background work in a flat app](../guides/jobs.md#background-work-in-a-flat-app)), the
question lists it and says that it runs as trusted code with full database access. Every instance has a
built-in Administrator (`admin`) with no password, and there is no default password: `evlet serve` prints
`The built-in Administrator has no password yet. Set one with: evlet users set-password acme admin`.
Run that command, then open http://127.0.0.1:8000 and sign in as `admin`. `evlet dev` instead prints a
one-time [development sign-in link](#development-sign-in-links) that leads to "Set your password". The existing Docs, generated models, forms,
permissions, actions and private-file interfaces use the bundled browser UI.

`setup` creates `apps/`, `instances/` and a real isolated `.venv`, installs Evlet
there and verifies it. It does not create a database or start a service. Use
`--framework /reviewed/evlet.whl` for an offline/development artifact. Existing directories
are never overwritten. Commands discover the project from the current directory
or its parents. `--project /path/to/myproject` works before or after a command.

`setup` installs Evlet with the pip bundled in the new `.venv`, using the existing pip
index, mirror and `PIP_FIND_LINKS` configuration. Offline installs need Evlet's dependency
wheels; a local `--framework` path alone does not provide them. If installation fails,
setup removes only the new project it created.

### Setup in one go

`setup` can also run the commands above for you:

```sh
evlet setup myproject --app notes,crm --instance acme --dev
evlet setup myproject --get https://github.com/co/notes.git,ssh://git@github.com/co/crm.git --instance acme --dev
evlet setup myproject --app notes --instance acme --host erp.example.com
```

The steps run in this order, each through the code of its own command:

1. Create the project, as `evlet setup` does.
2. `--app` creates new apps, as `evlet app NAME` does.
3. `--get` fetches apps from Git, as `evlet app --get URL` does: static validation
   first, then a trust question before any app code runs or is built.
4. `--instance` creates the instance, as `evlet instance NAME` does.
5. One `evlet install` installs every app with its dependencies in order. It asks
   once whether you trust them and writes one backup.
6. `--dev` starts `evlet dev` on 127.0.0.1, which prints a one-time sign-in link for
   the built-in Administrator. `--host` prepares a public site
   ([Serve a site on a domain](../operations/deploy.md)). With neither, it stops after
   installing and prints the command that starts the site.

`--endpoint` gives the project an endpoint that runs its instances, with a portal and a project MCP; in
development it then serves on 127.0.0.1:7999 and prints a sign-in link. `evlet setup --endpoint` without a folder
adds one to the project you are in, and `--endpoint-host HOSTNAME` prepares it behind Caddy for a server
([project endpoint](../operations/project-endpoint.md)). It cannot be combined with `--dev` or `--host`: the endpoint runs the
instances.

`--app` and `--get` take comma lists, can be repeated and can be combined. Git URLs
follow the [fetch rules](#dependencies-and-git): HTTPS or `ssh://`, no passwords;
write `ssh://git@github.com/co/crm.git`, not `git@github.com:co/crm.git`. `--trust`
answers the trust questions with yes for the whole run; review the apps first.
Without it each question is asked in the terminal, and with no terminal the run
stops. `--port` picks the port for `--dev` or the service (default 8000).

If a step fails, the message names it. Fix the cause and run the same command
again. Steps already done are skipped: an existing project, app or instance is
reused, apps already in `apps.lock` are not installed again, and an app fetched from
the same URL is not fetched again. Without any of these options, `evlet setup` works
exactly as before and refuses an existing folder.

## Commands

```sh
evlet setup myproject
evlet setup myproject --app notes,crm --instance acme --dev
evlet setup myproject --app notes --instance acme --host erp.example.com
evlet project
evlet project new-id
evlet project mode production
evlet project hosting shared
evlet app notes
evlet app --get https://github.com/company/notes.git
evlet app --list
evlet app visits --custom acme
evlet build --trust
evlet instance acme
evlet instance --list
evlet instance new-id acme
evlet instance --archive acme
evlet archives
evlet archives restore 01hc1sd9vc1ye
evlet archives trash 01hc1sd9vc1ye
evlet install notes --instance acme --trust
evlet install site --instance acme --trust --yes
evlet serve acme --port 8000
evlet restart acme
evlet restart acme --check
evlet upgrade acme
evlet --version
evlet dev --instance acme
evlet dev-link
evlet migrate acme --trust
evlet migrate acme --plan --trust
evlet migrate acme --trust --allow-destructive
evlet makemigration people --instance acme --name dependents --trust
evlet ids check acme
evlet activity verify acme
evlet ledger list --instance acme
evlet jobs list --instance acme
evlet backup --instance acme
evlet restore instances/acme/data/backups/20261112T061500000000Z.sqlite3 --instance acme
evlet export --instance acme --out acme.zip
evlet import acme.zip ../acme-copy --new-ids
evlet routes acme
evlet proxy acme --caddy --check
evlet proxy --endpoint --caddy
evlet host add acme www.example.com --root site.www --apply
evlet host remove acme www.example.com --apply
evlet host list acme
evlet sites create acme home
evlet sites put acme home ./build
evlet sites publish acme home
evlet sites rollback acme home
evlet link-user acme buyer customer 42
evlet controls grant acme mariam
evlet users reset-two-step acme mariam
evlet users set-password acme mariam
evlet users set-email acme admin ops@example.com
evlet unblock acme
evlet secrets rotate acme
evlet playground --port 8000
evlet docs --port 8001
```

`evlet --help` lists the commands in groups: Start (`setup`, `import`, `project`, `app`, `instance`, `install`),
Develop (`dev`, `dev-link`, `playground`, `docs`, `build`), Change (`makemigration`, `migrate`,
`upgrade`), Operate (`serve`, `restart`, `routes`, `proxy`, `host`, `sites` ([Instance sites](../guides/sites.md)), `link-user`, `jobs`,
`ledger`, `backup`, `export`), Recover (`restore`, `users`, `unblock`, `controls`, `secrets`, `ids`, `activity`) and
Connector (`login`, `logout`, `describe`, `mcp`). `install`, `migrate` and `dev` build the apps
themselves, so `evlet build` is optional: it only checks and builds ahead of time.

Every command that takes an instance accepts it either way: as a name (`evlet dev acme`,
`evlet install notes acme`, `evlet backup acme`, `evlet jobs list acme`) or as `--instance acme`
(`evlet serve --instance acme`, `evlet users set-password --instance acme mariam`). The forms in
the list above keep working. `serve`, `migrate`, `dev`, `install`, `makemigration`, `backup`,
`restore`, `dev-link`, `jobs list` and `ledger list` use the only instance when the project has
one; the others always need the name. Giving two different names is refused.

`evlet install` creates the tables of an app that is new to the instance straight from its
models, as on a first install, also when the instance already has other apps; the app's
existing migrations are recorded without running (their seed steps run). It prints the app
(`Tables created from the models of sales`) and that later changes need a migration. On a new
instance the framework's own steps are summarised (`Framework tables: created (18 framework
migrations recorded)`); on an existing database each one that ran is listed. Applied app
migrations are named as `notes 0001_changes`.

### Project and instance ids

Every project and every instance has an id, in the [record id](../internal/record-identity.md) format:
13 lowercase letters and digits such as `01hc1sd9vc1ye`, safe as a DNS label, ordered by time, with
the creation date readable from it. They are made locally, so nothing here can promise they are
unique across the world: two ids collide only when they are made in the same millisecond and draw
the same 21 random bits. Evlet Cloud keeps the registry and refuses a duplicate when a project or
instance registers with it.

- **The project id** is in `project.json` at the project root: `{"id", "created", "mode"}`, with
  `mode` `development` unless set otherwise. `evlet setup` writes it. A project made before project ids
  gets one the first time any project command runs, which prints it once on stderr
  (`Project id: 01hc1sd9vc1ye`). Commit `project.json` with the project: a clone has the same id on
  purpose. Run `evlet project new-id` to give a fork its own id; its instances keep theirs. When the
  project folder cannot be written (a service account that may only read it), commands run without
  an id until its owner runs one.
- **The instance id** is in the instance's database, in the one-row table `evlet_instance` that
  framework step `0018_instance_id` adds, so an existing instance gets its id when it migrates.
  Backups and restores keep it: a restore is the same instance. The row also names the instance
  folder the id was made for.
- **A copied folder.** When two instances of a project report the same id, the one whose id was
  made for another folder refuses to serve and names the fix: `evlet instance new-id <name>` gives
  it its own id (stop it first; other commands still work on it). A backup of one instance restored
  into another is a copy in the same way.
- **Archived.** `evlet instance --archive NAME` (or `--delete NAME`, which does the same) stops nothing itself: stop
  the instance first. It writes a final backup and moves the folder to the archive root, keeping its id.
  `evlet archives` lists the archives by id, `evlet archives restore ID` brings one back, and `evlet archives trash ID`
  removes one for good, the only permanent delete ([Archives](../operations/archives.md)).

`evlet project` prints the project id, its creation date, mode, endpoint (its address and whether it
answers, or `none`; see [project endpoint](../operations/project-endpoint.md)) and each instance with its id. `evlet instance --list` adds the id as a third column. Controls shows both
ids on its Overview ([Controls](../guides/controls.md)); they are never shown to signed-out visitors or
on public hosts. `evlet project mode production|development` rewrites only the `mode` key of
`project.json`; it is a shell command, and no HTTP route can change it. With an endpoint, `production`
refuses until the endpoint has a public host and the owner has set up two-step sign-in. The project tools follow the
new mode from their next call (in production the develop tools are gone); restart the endpoint so its instances,
Docs and sign-in follow it too. `evlet project hosting shared|standard` rewrites only the optional `hosting` key
(`standard` when absent); instances read it when they start, and `shared` refuses local and private addresses in
connections an instance admin sets up ([Shared hosting](../operations/production.md#shared-hosting)).

`evlet endpoint` serves the project endpoint and runs every instance as its child process; `evlet endpoint link`
prints a new one-time sign-in link for the owner in development ([project endpoint](../operations/project-endpoint.md)).

`evlet agent` serves the server agent, which runs every project's endpoint under `--root` (`/srv/evlet` by default);
`evlet agent setup` makes it, `evlet agent status` shows it, `evlet agent password set|reset|off`,
`evlet agent sessions list|revoke` and `evlet agent link` manage the owner's sign-in from the server shell, and
`evlet agent remove` removes it and keeps the projects ([The server agent](../operations/server-agent.md)).

`python -m evlet` accepts the same commands. It drops the working directory from
`sys.path` before loading apps, but modules Python imports at startup can still be
shadowed by files there; run it with `python -P -m evlet` (or set
`PYTHONSAFEPATH=1`) when working inside an app folder. Project commands that
delegate to `.venv` already use `-P`. When the `evlet` you typed and the Evlet in the project's
`.venv` differ, the command prints a note naming both versions before it runs with the `.venv` one.
`evlet --version` prints this Evlet's version and, inside a project, the version in its `.venv`. The original `new` command keeps its
existing contract. `evlet controls grant` makes a user an active admin from the server shell when nobody can open Controls; it keeps the allowed networks set in Controls and says when they still lock you out, and `--clear-allowlist` clears them too ([Access](../guides/controls.md#access)). `evlet users set-password <instance> <username>` asks twice for a new password (no echo, never printed), applies the password minimum (config.py's `Security(password_min=...)` for admins, the Controls setting for everyone else) and the normal password rules, ends the user's sessions, AI assistants and API keys, and is audited as `cli`. `evlet users set-email <instance> <username> <email>` checks the address, sets it as the user's email for notifications and is audited as `cli`; use it to give the Administrator an address or to recover one. `evlet users reset-two-step` clears a user's two-step sign-in so they set it up again ([Set-up at sign-in: trust on first use](../guides/two-step-sign-in.md#set-up-at-sign-in-trust-on-first-use)). `evlet unblock <instance>` clears every sign-in lock and block at once: locked usernames, blocked networks and the other counters in `evlet_login_limits`. It prints how many it cleared, is audited as `cli`, and takes effect in every process serving the instance ([Sign-in limits](../operations/production.md#sign-in-limits-and-password-hashing)). Python code can do the same with `evlet.auth.unblock_sign_ins(database, actor)`. `evlet secrets rotate` re-encrypts connector secrets, mailbox sign-ins, two-step secrets and backup codes under a new `secret.key` ([Controls](../guides/controls.md)). `login`, `logout`, `describe` and `mcp` are the connector
commands described in the [connector guide](../guides/mcp-clients.md). Each one shows its
options with `--help`, for example `evlet login --help`.
`evlet dev` selects the sole instance in a project. With several instances it
asks in a terminal; automation must pass `--instance`. Development rebuilds/reloads
Python, TS/JS and configuration changes, including file additions/deletions, and
runs the existing queue. It watches `apps/` and the instance folder; when Evlet itself
runs from a source checkout or an editable install (`pip install -e`), it watches the
Evlet package too, so framework edits reload the same way. It never applies model migrations
implicitly. When the instance cannot start, for example after a model error or a schema edit
that has no migration yet, `evlet dev` keeps listening: every page answers 503 with the error
(for a schema edit, each changed model and field, and the commands to run), the terminal shows
the same, and the browser page checks again every two seconds. A failed start holds no instance
lock, so run `evlet makemigration <app> --instance <instance>` and `evlet migrate <instance>` in
another terminal while `evlet dev` keeps running; it starts the instance as soon as the migration
changed the database, and a source fix reloads it as usual. While the instance runs normally,
`migrate` still refuses with "Instance is in use": stop the server first.
Under `evlet dev` and `evlet serve`, logged tracebacks, and CLI errors, name your own files under
`apps/` rather than the build copies in `.evlet/builds/` the server imports; HTTP error responses
carry no paths. When an app fails to import while
building (`build`, `install`, `migrate`, `makemigration`), the error is one line,
`apps/<app>/<file>.py:<line>: <Type>: <message>`; set `EVLET_DEBUG=1` for the full traceback
with the same paths.
`migrate --plan` writes nothing and says `Planned with Evlet X`, the version that made the plan. It builds the apps against a temporary copy of the
instance database and prints the pending migrations, the pending Evlet framework migrations
([Upgrade Evlet](../guides/upgrade-evlet.md)), each model, field and property that
differs from the migrations, and for each app a suggested migration to review
([Planning a migration](migrations.md#planning-a-migration)). `evlet makemigration <app>
--instance <instance>` writes that suggestion into a flat app's `migrations/` folder as
`m<number>_<name>.py` (`--name` sets the name, default `changes`). It refuses when nothing
changed and never overwrites a file. State fields are written with their steps (rules and labels
are behaviour, not schema). Review the file, fill in any `...` or `#` note, then run
`migrate`; a line still marked `# copy what ... stands for from models.py` is refused with its
file and line before anything is imported. Like `migrate`, both import the apps, so changed sources need `--trust`.
`migrate --allow-destructive` lets `DropField` delete the columns and values of retired
fields, and `DeleteModel` delete a removed model with its rows and attachment files; without it
such a migration is refused. The backup `migrate` writes before every change
holds the deleted values. `migrate --allow-maintenance` lets `RunData` steps declared with
`maintenance=True` write confirmed, tracked and posted records; each one is recorded in the Controls
audit log ([Data steps](migrations.md#data-steps)).
`migrate --recompute-posted` lets the `Recompute` operations of that run recalculate posted
records too; it prints how many changed, and each one gets an Activity entry
([Recalculating stored values](migrations.md#recalculating-stored-values)). Without the flag, posted
records keep their saved results. Normal
`serve` checks locked source versions and content; run `migrate` to record an
intentional source change. Use `serve --jobs` to enable the short-task queue in
that process. No worker is mandatory.

### Development sign-in links

`evlet dev` and `evlet playground` print a one-time sign-in link at startup, like
`bench browse --user` in Frappe:

```text
The admin account has no password yet. Open this link to sign in and choose one (works once, for 10 minutes):
  http://127.0.0.1:8000/_dev/signin?token=...
```

Every instance has the built-in System Administrator (`admin`), with no password at
first ([The Administrator](../guides/controls.md#the-administrator)). The first link signs it in and opens a
"Set your password" screen that follows config.py's admin minimum. When admins need two-step
sign-in (`Security(admin_two_step=True)`, the default), that session then ends and the
authenticator set-up follows, as at a normal sign-in; finishing it opens the app. Later starts
print `Sign in as admin (works once, for 10 minutes): ...` and the link signs straight
in, sent to `/`. The sign-in page never offers a "Sign in as administrator" button: the link is
only printed in the terminal of the person who started the server.

`evlet dev` prints a new link each time it reloads. Run `evlet dev-link` from
another terminal for a fresh link when the first is used or expired. Inside a
project it serves the project's instance (`--instance` picks one, `--port` matches
`evlet dev --port`). Outside a project, or with `--playground`, it finds the running
`evlet playground` (`--port` picks one when several run).

- The link signs in the user named by `--user NAME`. Without it, the link uses
  the built-in Administrator.
- No account is created: the instance has the Administrator from the start. Other admin
  accounts an instance already has stay unchanged.
- `--no-link` on `evlet dev` or `evlet playground` skips the startup link. The browser setup
  page then asks for the first admin; choosing the username `admin` there gives the
  Administrator its password.
- The app itself serves `/_dev/signin` on the same host and port. The route exists
  only under `evlet dev` and `evlet playground`. `evlet serve`, tenant applications
  and deployments answer 404.
- The server must be bound to loopback and the request must come from a loopback
  client. Host, origin and cross-site checks are the same as for every request.
- Only a SHA-256 hash of the token is stored, in `evlet_dev_links`. A token works
  once and expires after 10 minutes.
- Each use starts a normal session through the framework's session code, with the
  usual cookie (HttpOnly, SameSite=Strict), CSRF token and session length. The
  audit log records it as "Signed in with a development link".
- The session counts as a finished two-step sign-in. Only someone with this
  instance's files can make a link, which is as strong as a second step. The first password
  is the exception above: the account then sets up two-step sign-in when its role needs it.
- Every account, tenant, row, field and action check still applies to the user.
- Passwords are never printed. The token is printed because it is single-use,
  local and short-lived.

`scripts/playground.sh` prints the same kind of link for the contributor Playground;
`bash scripts/playground.sh --link` prints a fresh one.

`ids check` reports model rows whose id is empty, zero or negative, which only raw SQL can write, and
model tables whose database does not yet refuse id changes (run `evlet migrate`). It reads without
writing, works before `evlet migrate`, and exits with 1 when there is any problem. It never rewrites an
id; see [Only Evlet makes ids](models.md#only-evlet-makes-ids).

`activity verify` checks the hash chains of tamper-evident record [Activity](../guides/activity.md) in an
instance's database, read only and in one snapshot. It prints one line per break and
exits with 1 when there is any. An instance with framework migrations pending is refused: run
`evlet migrate` first. `evlet journal verify`, its name before, fails with a pointer to it.

`ledger list` prints each [ledger model](../guides/ledger.md) with its table, row count and its
`append_only`, `activity`, `timestamps` and `period` settings, read from one snapshot without writing.

`jobs list` prints the newest 100 background jobs with their state, attempts and the progress
they last committed, such as `40 of 100 (40%) Up to customer 40`. It runs while the instance
serves. Payloads, checkpoints and exception messages are not shown; see
[Progress and long jobs](../guides/jobs.md#progress-and-long-jobs).

`playground` works outside a project, uses temporary demo data, and removes that
data on exit. It runs the existing framework examples with their generated screens.
It does not read `EVLET_DATABASE`, create an app or touch customer instances.
`docs` serves this installed version's guides locally without a login or database.
`routes` loads the installed apps and the optional `routes.py` the same way `serve`
does, then prints the resolved hosts and paths, marking locked rows and where each
row came from. See [Frontends and routing](../concepts/routing.md).
`proxy` prints a Caddy (`--caddy`) or nginx (`--nginx`) configuration for the
instance hosts, refusing `/controls` and `/docs` on portal sub-hosts and framework `/_/`
paths other than the MCP, OAuth and mailbox sign-in routes. It refuses a request whose
`Host` differs from the TLS server name: the Caddy file starts with a global options block
that turns on `strict_sni_host`, and each nginx server answers such a request with 421.
`--write PATH` writes it to that file instead; nothing else is written and no service is reloaded.
`--check` reports where each host's A and AAAA records point. It warns when a host
points at a public address this server cannot see as its own (behind NAT), and exits
with status 1 only when a host has no record, or points only at private addresses while
this server has a public one. `--ip` names this server's public address.
`install` offers a host for each frontend of a newly installed app that sets
`suggested_host` ([Public websites](../guides/hosts-and-realms.md#public-websites)), when the instance has a domain:
`<label>.<instance domain>`, such as `www.erp.example.com`, or a domain you type. `--yes`
takes the suggestion without asking, and `--no-host` offers nothing. Without a terminal and
without `--yes`, it only prints the `evlet host add` command. It writes the `Host(...)` line
into `instances/<name>/routes.py` and nothing else; run the printed `evlet host add ... --apply`
to check DNS, update Caddy and restart the service.
`link-user` links an account to a record, such as a portal user to their customer,
for row scopes like `own_customer`, or a staff user to their employee record for a
team scope (`Hierarchy.team`). `--remove` removes the link. Both are written to the Controls
audit log as `cli`.

## App package

The default scaffold is a single package root:

```text
apps/notes/
  __init__.py
  pyproject.toml
  setup.py
  models/__init__.py
  models/item.py
```

Models, reports, nested services and workspaces are discovered automatically. Permissions are
declared on resources, with default denial. See the
[app layout guide](app-layout.md) for the complete contract and optional
`reports/`, `services/` and `migrations/` directories. An optional `workspaces.py`
declares the app's sidebars ([Workspaces](../guides/workspaces.md)).

The following nested layout remains available with `evlet app notes --legacy`:

```text
apps/notes/
  pyproject.toml
  README.md
  .gitignore
  notes/
    __init__.py
    hooks.py
    permissions.py
    models/__init__.py
    actions/__init__.py
    migrations/__init__.py
  tests/test_models.py
```

Apps contain reusable Python definitions and can have their own Git repositories,
versions and distributions. Their `pyproject.toml` uses standard Python metadata:

```toml
[project]
name = "notes"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = ["evlet>=0.6.0,<0.7"]

[tool.evlet]
app = true
title = "Notes"
```

`[tool.evlet]` takes `app = true`, an optional `title`, and `proprietary = true` for an app that is not
yours to give away: `evlet export` then refuses a project or instance that holds it
([Export and import a project](../operations/export.md#only-your-own-apps)).

Use a lowercase Python package name, at most 48 characters, with letters, digits
and underscores. Framework, standard-library and installed-library names are reserved. The current
legacy layout is a package directly below the app directory, with a static name/version
and an explicit `hooks.py`; `src` layouts and dynamic metadata are not supported.
Keep customer data and secrets in instances, outside the app repository.

`notes/hooks.py` exports an `AppDefinition`:

```python
from evlet import AppDefinition
from .models import models
from .permissions import rules
from .migrations import migrations

app = AppDefinition(
    models=models,
    permissions=rules,
    migrations=migrations,
)
```

The contract composes the existing APIs. It also accepts `children`, `attachments`,
`tasks` and `schedules`, and `proprietary=True` for an app `evlet export` may not take along. An empty `views=()` is accepted; a non-empty one is refused, since
there are no Python pages. App directories and
Python source stay private. Hooks, helpers and `@action` methods are trusted code.

Models, actions, routes, permission rules and task names must not conflict across
apps. The generated starter preserves the complete app name, including underscores,
in its example model prefix. Handwritten models must still have unique names.
Permission rules use existing `(role, model): Rule(...)` pairs. Duplicates fail
installation rather than silently replacing another app's rules. HTTP clients and
cross-app user workflows must continue through permission-checked interfaces.
Direct Python sessions and handlers are trusted administrator code.

Actions are `@action` methods on the models; one that needs the instance's queue calls
`self.context.enqueue(task, payload)` inside its transaction.

## Dependencies and Git

The static fetch phase validates metadata, Python/Evlet compatibility, requirement
syntax, package paths and the resolved commit without executing app code. Sources
are staged and moved into `apps/` only after validation. HTTPS and `ssh://` URLs
are supported. Passwords must stay in your Git credential setup, outside URLs.
Credential helpers are not inherited by the isolated fetch command; private
repositories can use SSH with an existing agent. Local paths, submodules, direct
URL requirements and app-dependency extras are not supported in this first CLI.

After static fetch, `app --get` requires trust before preparing dependencies and
building immediately. Refusal leaves a clearly unbuilt source checkout. Build
and install resolve local apps in dependency order and prepare external Python
dependencies/editable app packages only in the managed project `.venv`.
Legacy projects retain explicit environment management. Circular or incompatible
dependencies fail. Merely passing static validation does not establish trust.

## Migrations, lockfiles and recovery

Each app supplies its complete ordered history of existing `Migration` objects.
Use `CreateModel` for new app models and the existing explicit operations for
schema changes. For a model whose table existed before the app adopted migrations, use
`CreateModel(Model, if_missing=True)`, which checks and keeps the existing table
([Adopting a table made before migrations](migrations.md#adopting-a-table-made-before-migrations)). Keep published migration schemas frozen. The generated initial
legacy migration contains a frozen copy of its starter model, separate from the live
model definition. The installer prefixes migration
names with the app identity and preserves the combined database's applied order.
A later release of one app can append migrations after another app's history.
Checksums reject changed, removed or reordered applied migrations.

A changed installation validates contributions, creates a SQLite backup, and runs the
migration batch against a staged copy, followed by any pending Evlet framework
migrations. It initializes the existing services and
registers schedules there. Only after validation does it publish the database,
record the installed manifest and atomically replace `apps.lock`. A failed staged
migration leaves the active database, lock and private files intact. Backups stay
under `data/backups/`; unchanged migrations validate without another backup; retain matching source revisions and private files as part
of your backup policy. SQL backups alone do not include uploaded file bytes, and a database
restored without its `secret.key` can't open two-step sign-in secrets; keep the key with it.

The lock records each app's version, source, full Git commit when available, and
SHA-256 of included source files. Its `evlet` entry records the Evlet version and
last framework migration; an instance with a different entry refuses to serve until
`evlet migrate` runs ([upgrade an app](../guides/upgrade-an-app.md)). Flat apps include their package root; legacy apps
include `pyproject.toml` and the nested package. Legacy apps skip only
`__pycache__` and `.pyc` files, so existing locks stay valid. Flat apps also skip
dotfiles and dot-folders (such as `.env` and `.git`), `node_modules`, `*.egg-info`,
folders containing `pyvenv.cfg`, and root-level `build`, `dist` and `tests`.
Skipped files are neither hashed nor copied into a build, so they cannot be imported. The database stores the actual installed
manifest separately. Git revisions identify repository sources; the content hash
also detects uncommitted changes. Reproducing an uncommitted/local app requires
preserving those exact source files. The lock is not a source-code archive. Local sources use project-relative paths.
Older absolute local paths remain readable when they identify the same app package;
`migrate` converts them and the database manifest together. Trusted Python code can
still import installed dependencies and access its environment; the lock is not a sandbox.

Imports inside registered app packages compile their Python source, including helpers first
loaded by actions or jobs. Stale bytecode caches are ignored and sourceless `.pyc`
helpers are rejected. Unrelated Python dependencies keep their normal import
behavior.

Python dependency constraints are verified against the active environment;
retain that environment's dependency lock for reproducible deployment.

Lifecycle commands and CLI servers hold an instance file lock. Stop servers and
other Python writers before installing or migrating. Direct Python consumers
must cooperate with that operational rule; arbitrary external writers cannot be
made safe by a CLI file lock. Several CLI server processes may share a running
instance on POSIX and Windows; migration needs the exclusive lock.

An interrupted database/lock publication leaves a recovery journal. Serving
refuses that state. Run `evlet migrate acme --trust` after reviewing the current
sources. Recovery reconciles the lock only when the database matches one of the
recorded states, then retries normal validation. Unknown mismatches fail closed
and require restoring the matching database, files, lock and app source together.

There are no automatic app update/removal, source checkout or rollback commands. Use
[Upgrade or retire an app](../guides/upgrade-an-app.md) for the supported workflow.

## Troubleshooting

An app source mismatch requires reviewing the changes and running an explicit
migration, even when only non-model source changed. A changed model without its
migration fails validation and preserves the installed state. A busy instance
requires stopping its server before retrying. Missing dependencies must be
resolved in the current Python environment or fetched into this project.

Framework contributors still need Node.js to build browser assets before creating
a wheel. `evlet setup` from a source checkout without them refuses with the two `npm`
commands to run instead of a pip build log. Run the frontend tests/build, Python tests, `python -m build`, and the
installed-package checks. Packaging copies the maintained source examples and
guides into the wheel; generated projects contain no framework copies.

Expected startup failures print a short message. Use `evlet serve acme --debug`
or `evlet dev --instance acme --debug` for a traceback. CLI shutdown and reload
close live-update streams before waiting for active requests.

Private Git repositories require an `ssh://` URL and configured SSH authentication.
Fetch disables global Git configuration, including HTTPS credential helpers, to
avoid running checkout hooks and filters.

