# Install Evlet once, create apps, create instances

The installed Python package contains the CLI, browser UI, Playground, templates
and documentation. Python 3.12 or later is required. Ordinary app development and
serving of Python-only apps need no Node.js, Vite, separate frontend server or
framework checkout. Native app extensions require Node 24.15+ or 22.22.2+ (the 22 LTS line) at build time.

For a step-by-step walkthrough, read [Your first site](getting-started.md).
See [What you can customize](customizing.md) and [App upgrades](app-upgrades.md) next.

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
`Schedule` objects, see [jobs-realtime.md](jobs-realtime.md#background-work-in-a-flat-app)), the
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
   ([below](#serve-a-site-on-a-domain-in-one-go)). With neither, it stops after
   installing and prints the command that starts the site.

`--endpoint` gives the project an endpoint that runs its instances, with a portal and a project MCP; in
development it then serves on 127.0.0.1:7999 and prints a sign-in link. `evlet setup --endpoint` without a folder
adds one to the project you are in, and `--endpoint-host HOSTNAME` prepares it behind Caddy for a server
([project endpoint](project-endpoint.md)). It cannot be combined with `--dev` or `--host`: the endpoint runs the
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
evlet app notes
evlet app --get https://github.com/company/notes.git
evlet app --list
evlet build --trust
evlet instance acme
evlet instance --list
evlet instance new-id acme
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
evlet secrets rotate acme
evlet playground --port 8000
evlet docs --port 8001
```

`evlet --help` lists the commands in groups: Start (`setup`, `project`, `app`, `instance`, `install`),
Develop (`dev`, `dev-link`, `playground`, `docs`, `build`), Change (`makemigration`, `migrate`,
`upgrade`), Operate (`serve`, `restart`, `routes`, `proxy`, `host`, `sites` ([sites.md](sites.md)), `link-user`, `jobs`,
`ledger`, `backup`), Recover (`restore`, `users`, `controls`, `secrets`, `ids`, `activity`) and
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

Every project and every instance has an id, in the [record id](internal/record-identity.md) format:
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

`evlet project` prints the project id, its creation date, mode, endpoint (its address and whether it
answers, or `none`; see [project endpoint](project-endpoint.md)) and each instance with its id. `evlet instance --list` adds the id as a third column. Controls shows both
ids on its Overview ([controls.md](controls.md)); they are never shown to signed-out visitors or
on public hosts. `evlet project mode production|development` rewrites only the `mode` key of
`project.json`; it is a shell command, and no HTTP route can change it. With an endpoint, `production`
refuses until the endpoint has a public host and the owner has set up two-step sign-in. The project tools follow the
new mode from their next call (in production the develop tools are gone); restart the endpoint so its instances,
Docs and sign-in follow it too.

`evlet endpoint` serves the project endpoint and runs every instance as its child process; `evlet endpoint link`
prints a new one-time sign-in link for the owner in development ([project endpoint](project-endpoint.md)).

`python -m evlet` accepts the same commands. It drops the working directory from
`sys.path` before loading apps, but modules Python imports at startup can still be
shadowed by files there; run it with `python -P -m evlet` (or set
`PYTHONSAFEPATH=1`) when working inside an app folder. Project commands that
delegate to `.venv` already use `-P`. When the `evlet` you typed and the Evlet in the project's
`.venv` differ, the command prints a note naming both versions before it runs with the `.venv` one.
`evlet --version` prints this Evlet's version and, inside a project, the version in its `.venv`. The original `new` command keeps its
existing contract. `evlet controls grant` makes a user an active admin from the server shell when nobody can open Controls; it keeps the allowed networks set in Controls and says when they still lock you out, and `--clear-allowlist` clears them too ([controls.md](controls.md#access)). `evlet users set-password <instance> <username>` asks twice for a new password (no echo, never printed), applies the password minimum (config.py's `Security(password_min=...)` for admins, the Controls setting for everyone else) and the normal password rules, ends the user's sessions, AI assistants and API keys, and is audited as `cli`. `evlet users set-email <instance> <username> <email>` checks the address, sets it as the user's email for notifications and is audited as `cli`; use it to give the Administrator an address or to recover one. `evlet users reset-two-step` clears a user's two-step sign-in so they set it up again ([settings.md](settings.md#set-up-at-sign-in-trust-on-first-use)). `evlet secrets rotate` re-encrypts connector secrets, mailbox sign-ins, two-step secrets and backup codes under a new `secret.key` ([controls.md](controls.md)). `login`, `logout`, `describe` and `mcp` are the connector
commands described in the [connector guide](connector.md). Each one shows its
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
([app-upgrades.md](app-upgrades.md#upgrade-evlet)), each model, field and property that
differs from the migrations, and for each app a suggested migration to review
([model-engine.md](model-engine.md#planning-a-migration)). `evlet makemigration <app>
--instance <instance>` writes that suggestion into a flat app's `migrations/` folder as
`m<number>_<name>.py` (`--name` sets the name, default `changes`). It refuses when nothing
changed and never overwrites a file. State fields are written with their steps (rules and labels
are behaviour, not schema). Review the file, fill in any `...` or `#` note, then run
`migrate`; a line still marked `# copy what ... stands for from models.py` is refused with its
file and line before anything is imported. Like `migrate`, both import the apps, so changed sources need `--trust`.
`migrate --allow-destructive` lets `DropField` delete the columns and values of retired
fields; without it such a migration is refused. The backup `migrate` writes before every change
holds the deleted values. `migrate --allow-maintenance` lets `RunData` steps declared with
`maintenance=True` write confirmed, tracked and posted records; each one is recorded in the Controls
audit log ([model-engine.md](model-engine.md#data-steps)).
`migrate --recompute-posted` lets the `Recompute` operations of that run recalculate posted
records too; it prints how many changed, and each one gets an Activity entry
([model-engine.md](model-engine.md#recalculating-stored-values)). Without the flag, posted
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
first ([controls.md](controls.md#the-administrator)). The first link signs it in and opens a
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
- Nothing creates accounts any more: the instance has the Administrator from the start.
  Instances that already have other admins (such as `admin` or `demo-admin` from 0.4.1 and
  earlier) keep them unchanged.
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
id; see [model-engine.md](model-engine.md#only-evlet-makes-ids).

`activity verify` checks the hash chains of tamper-evident record [Activity](activity.md) in an
instance's database, read only and in one snapshot. It prints one line per break and
exits with 1 when there is any. An instance with framework migrations pending is refused: run
`evlet migrate` first. `evlet journal verify`, its name before, fails with a pointer to it.

`ledger list` prints each [ledger model](ledger.md) with its table, row count and its
`append_only`, `activity`, `timestamps` and `period` settings, read from one snapshot without writing.

`jobs list` prints the newest 100 background jobs with their state, attempts and the progress
they last committed, such as `40 of 100 (40%) Up to customer 40`. It runs while the instance
serves. Payloads, checkpoints and exception messages are not shown; see
[jobs-realtime.md](jobs-realtime.md#progress-and-long-jobs).

`playground` works outside a project, uses temporary demo data, and removes that
data on exit. It runs the existing framework examples with their generated screens.
It does not read `EVLET_DATABASE`, create an app or touch customer instances.
`docs` serves this installed version's guides locally without a login or database.
`routes` loads the installed apps and the optional `routes.py` the same way `serve`
does, then prints the resolved hosts and paths, marking locked rows and where each
row came from. See [routing.md](routing.md).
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
`suggested_host` ([routing.md](routing.md#public-websites)), when the instance has a domain:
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
declares the app's sidebars ([ui.md](ui.md#workspaces)).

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
dependencies = ["evlet>=0.4.0,<0.5"]

[tool.evlet]
app = true
title = "Notes"
```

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
`tasks` and `schedules`. Apps scaffolded before 0.4 pass `views=views` with an empty
`views`; that still works, but Python pages were removed in 0.4. App directories and
Python source stay private. Hooks, helpers and `@action` methods are trusted code.

Models, actions, routes, permission rules and task names must not conflict across
apps. The generated starter preserves the complete app name, including underscores,
in its example model prefix. Handwritten models must still have unique names.
Permission rules use existing `(role, model): Rule(...)` pairs. Duplicates fail
installation rather than silently replacing another app's rules. HTTP clients and
cross-app user workflows must continue through permission-checked interfaces.
Direct Python sessions and handlers are trusted administrator code.

Actions are `@action` methods on the models; one that needs the instance's queue calls
`self.context.enqueue(task, payload)` inside its transaction. `AppDefinition(actions=...)` was
removed in 0.4.11 with `Action(...)`.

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

## Instance configuration and isolation

```text
instances/acme/
  config.py
  routes.py        (optional)
  apps.lock
  data/database.sqlite3
  data/backups/
  files/private/
  secret.key       (URL-safe base64 keys, mode 0600; created when a secret is first kept)
```

Creation writes only `config.py` and an empty `apps.lock`. The database and private
files are created when needed. Public files and log directories are reserved for
future use; they are not exposed automatically. Process logs go to the terminal
or the configured process supervisor. An instance owns its accounts, sessions,
records, attachments, jobs, schedules, events and migration history. Several apps
share those services inside one instance. Different instances have separate
SQLite databases and bound private-file directories.

```python
from evlet import Instance

instance = Instance(name="acme", domain=None, timezone="UTC")
```

`routes.py` is optional trusted Python that moves app frontends, sets the primary
host and sub-hosts, and moves Docs or turns them on or off. It must be a regular file inside the instance folder,
not a symbolic link. Without it every frontend mounts at its default path and the
URLs are unchanged. Docs are on in development and off once a domain or primary host
is set. See [routing.md](routing.md).

Behind a reverse proxy, set `trusted_proxies=("127.0.0.1", "::1")` (addresses or
CIDR ranges) so client addresses come from `X-Forwarded-For`. It is empty by default.

Next to `instance`, config.py sets the sign-in rules. `evlet instance` writes them with their defaults and a
short comment:

```python
security = Security(password_min=15, admin_two_step=True, two_step=False, admin_sign_in=False)
```

- `password_min`: 1 to 64 characters (15). 1 means no rule: even "1" is a password.
- `admin_two_step`: admins, the built-in Administrator too, must use two-step sign-in (on).
- `two_step`: everyone else must use it too (off). Controls can turn it on or off.
- `admin_sign_in`: the sign-in page opens with the username `admin` filled in (off).
- `session_hours` 1 to 168 (12) and `lockout` 3 to 50 failed sign-ins (5).

Admins always follow config.py. Controls can change the password minimum and two-step sign-in
for everyone else in either direction, and can only shorten sessions and the lockout
([controls.md](controls.md#security-rules)). A `config.py` from 0.4.1 or earlier without
`security` keeps the defaults.

`database` and `storage` are reserved and optional. They default to `"sqlite"` and
`"local"`, the only values accepted today. New `config.py` files leave them out.
Older files that set them to those values keep working.

The CLI supports SQLite/local storage. Tenant routing, S3 and other framework APIs
remain available through explicit Python configuration. Do not point the new installer at an existing unmanaged database.
It will reject it rather than adopt it. Existing Playground data stays in place.

`evlet serve` never prints sign-in links. While the built-in Administrator has no password
it prints `The built-in Administrator has no password yet. Set one with: evlet users set-password
acme admin` at start.

For a conventional deployment, provision the administrator locally first, then
set `domain="app.example.com"`. This selects that exact HTTPS origin, secure
cookies and disables browser administrator setup. Terminate TLS with a reverse
proxy and manage the process through normal infrastructure. A non-loopback bind
requires a configured domain. The CLI does not configure DNS, TLS, system services,
proxy trust or public deployment. This is not a production-readiness claim.

### Serve a site on a domain in one go

```sh
evlet setup myproject --app notes --instance acme --host erp.example.com
```

Run it on the Linux server as the user that will run the service, not as root.
After installing the apps it:

1. Asks in the terminal for a password for the built-in Administrator (twice, not
   shown). A site on a domain cannot set its first password in the browser, so this
   happens here, with the admin password rule from config.py. It is audited as `cli` and
   skipped when an account can already sign in.
2. Sets `domain="erp.example.com"` and `trusted_proxies=("127.0.0.1", "::1")` in
   `instances/acme/config.py`. If you edited that file, it stops and asks you to set
   the domain yourself.
3. Writes `deploy/evlet-acme.caddy` (the `evlet proxy acme --caddy` output) and
   `deploy/evlet-acme.service`, a systemd unit like the one below that runs
   `evlet serve acme --jobs` on 127.0.0.1. Caddy is the only public listener.
4. Checks DNS like `evlet proxy acme --check`. `--ip` is never required. A host that
   resolves to an address of this server passes. Behind NAT, as on most cloud servers,
   the server sees only a private address, so a host that points at a public address
   gets one warning line, such as `erp.example.com points at 84.12.169.35. If that is
   not this server, fix its A record. Ports 80 and 443 must be open.`, and setup goes on;
   Caddy keeps retrying the certificate. It stops only when the host has no A or AAAA
   record, or points only at private addresses while this server has a public one.
   `--ip` names this server's public address when you want an exact match. Once a
   check passes with it, the address is kept in `deploy/server.json` and used by later
   runs; a new `--ip` replaces it.
5. Prints the privileged steps: copy the two files into `/etc/systemd/system/`
   and `/etc/caddy/`, copy `deploy/evlet-global.caddy` to `/etc/caddy/`, add an `import`
   line for the site to the end of `/etc/caddy/Caddyfile` and one for the global options
   to its first line, then `systemctl daemon-reload`, `systemctl enable --now evlet-acme` and
   `systemctl reload caddy`, each with `sudo`.

`deploy/evlet-global.caddy` holds Caddy's global options, which turn on `strict_sni_host`
so that Caddy refuses a request whose `Host` differs from the TLS server name. Caddy reads
global options only from the first block of the Caddyfile, so this file is imported on line 1
and the site file has none. If your Caddyfile already starts with a global options block of its
own, `--apply` stops and asks you to add these lines inside it:

```text
	servers :443 {
		strict_sni_host on
	}
```

Review the two files, then run those steps yourself, or run the same command again
with `--apply`. Every run writes both files again from the current Evlet. When the copy
in `/etc/caddy/` or `/etc/systemd/system/` differs, it says the copy is out of date, and
`--apply` installs the new one and reloads Caddy. When the unit changed, it also restarts
the service. After Caddy reloads, `--apply` asks
`https://erp.example.com/.well-known/oauth-protected-resource` a few times over about half
a minute and prints whether the site answers. This is information only: while Caddy is
still getting the certificate it says so and the command still succeeds. `--apply` shows each step before running it, and `sudo` asks for
your password; nothing runs with `sudo` without it. Caddy must already be installed;
Evlet does not install it. `--dev` and `--host` cannot be combined: development
servers and sign-in links stay on loopback. This prepares a single-server site; it
does not make Evlet production ready.

The Caddy site refuses `/_/*` from outside except the routes MCP clients and mailbox
sign-in need: `/_/mcp`, `/_/oauth/authorize`, `/_/oauth/token`, `/_/oauth/register`,
`/_/oauth/revoke`, `/_/mail/callback` and `/_/mail/continue.js`
([routing.md](routing.md#evlet-proxy)). The site file written by 0.4.0 refused all of
`/_/*`, so remote MCP got 404. To upgrade such a site, as the service user:

```sh
sudo systemctl stop evlet-acme
myproject/.venv/bin/python -m pip install -U evlet
evlet migrate acme --project myproject
evlet setup myproject --app notes --instance acme --host erp.example.com --apply
```

The last step writes the new Caddy site, installs it, reloads Caddy and starts the
service again.

`evlet serve` logs one warning line at start-up while the installed
`/etc/caddy/evlet-acme.caddy` still blocks one of those routes. It only reads that file;
nothing outside `--apply` changes `/etc` or calls `sudo`. Controls, AI, MCP has a
**Check** button that tests the public address from the server.

### Restart a site safely

On a server set up with `evlet setup --host --apply`, restart an instance with:

```sh
evlet restart acme
```

While a [project endpoint](project-endpoint.md#evlet-restart-and-evlet-upgrade) runs the instances, `evlet restart
NAME` and `evlet upgrade` ask it to restart or upgrade them instead (no `sudo`) and print its operation's output;
`--check` and `--service` still use systemd.

Run it on the server as the service user, inside the project or with `--project`. It
checks the instance first, so a working site is never restarted into a broken one. Each
check prints one line, `ok` or the problem in plain words:

- **Instance**: the instance exists, and `config.py` and `routes.py` load.
- **Apps**: the installed apps match `apps.lock` and import.
- **Routes**: the instance builds the way `evlet serve` builds it, so its route table resolves.
- **Migrations**: no Evlet framework or app migration is pending. If one is, it stops with
  `Run evlet migrate acme first`. It never migrates by itself.
- **Service**: the unit `/etc/systemd/system/evlet-acme.service` exists and runs
  `evlet serve acme` for this project. The port comes from its `--port` (8000 when it has none).

All checks only read, and the running service keeps going while they run. When one fails,
the command stops with exit status 1 and restarts nothing. When they all pass, it asks
`Restart evlet-acme now?`, shows `sudo systemctl restart evlet-acme` and runs it; `sudo`
may ask for your password. Then it waits up to 30 seconds for the unit's port to answer, such as
`http://127.0.0.1:8010/health`, sending the instance's domain as the `Host` header,
and prints `acme is back up at https://erp.example.com`. If the site does not answer in
time, it prints the last 20 lines of `journalctl -u evlet-acme` and exits with status 1.

A refusal looks like this:

```text
Instance: ok
Apps: ok (notes 0.1.0)
Routes: ok (primary host erp.example.com)
Migrations: pending: 0010_split_files. Run evlet migrate acme first
Service: ok (/etc/systemd/system/evlet-acme.service, port 8010)
Checks failed. evlet-acme was not restarted and keeps running as it was.
```

Options:

- `--check` runs the checks only and restarts nothing.
- `--yes` restarts without asking. Without a terminal, such as in a script, the command
  refuses unless `--yes` is given.
- `--service NAME` restarts another unit, for one you installed by hand. It must still run
  `evlet serve` for this instance.
- `--timeout SECONDS` waits longer or shorter for `/health` (default 30).

On a machine without systemd, such as a Mac, or for an instance with no unit, the Service
check says so and nothing is restarted. Stop the server and start it again with
`evlet serve acme` instead. `evlet dev` reloads by itself. A unit that does not run
`evlet serve` is not Evlet's: restart it by hand with `sudo systemctl restart NAME`.

### Upgrade Evlet on a server

On a server set up with `evlet setup --host --apply`, move an instance to a newer Evlet with:

```sh
evlet upgrade acme
```

It checks every affected service and prepares a copy of `.venv` outside the running environment,
then installs the new release into that copy with its pip. This uses the same index/mirror/offline
configuration as setup; failure discards the copy before stopping services. Its Python then prints a migration plan against a
staged database. Answering no, or failing installation or planning, leaves the live environment
and services unchanged.

After confirmation, it stops the services, captures final rollback backups including the last
accepted writes, verifies their lifecycle leases were released, and publishes the prepared
`.venv`. It migrates every affected instance before restarting any of them. Each restart runs
its checks and waits for `/health`.

On 0.x, the default upgrade stays within the current minor: 0.4.3 installs the newest 0.4.\*,
never 0.5. From 1.0 it stays within the current major. `--to VERSION` selects an exact version;
an older version is refused because going back requires restoring matching data.

If multiple installed instances share the project environment, the command refuses before pip
unless you pass `--all-instances`. This plans, stops, backs up, migrates and restarts all of them.
A sibling with no installed `evlet-NAME.service`, such as a development instance, is planned,
backed up and migrated too, but not started; start it yourself afterwards:

```sh
evlet upgrade acme --all-instances
```

A backup failure keeps the original environment and restarts its services. A failure after
publication retains the previous environment and every database backup, and prints a complete
rollback sequence. That sequence is also stored in `.evlet-upgrade.json`. Recover the whole
group before another upgrade; see [persistence-recovery.md](persistence-recovery.md). A successful
upgrade removes the temporary previous environment and retains the database backups.

Options: `--yes` upgrades without asking (needed without a terminal), `--service NAME` selects
the named instance's service (siblings use `evlet-NAME`), `--all-instances` includes installed
siblings, and `--to VERSION` picks the release. Preparing the environment needs space for one
copy of `.venv`. The first upgrade to 0.4.4 runs by hand, since 0.4.3 has no `evlet upgrade`:
install 0.4.4 with `.venv/bin/python -m pip install 'evlet==0.4.4'`, then follow
[app-upgrades.md](app-upgrades.md#upgrade-evlet).

**Evlet installed from source.** When the project's `.venv` has Evlet from source, such as
`pip install -e ~/src/evlet` from a git clone (pip records it in the dist-info's
`direct_url.json`), `evlet upgrade` leaves the framework alone: pip would replace the clone
with a release. It says so and names the place:

```text
Evlet is installed from source at /home/me/src/evlet, so evlet upgrade does not change the framework. Update that code with git. Backing up and migrating the instances on the code that is there now.
```

Update the clone with git first (for a non-editable source install, also reinstall it with
`pip install PATH`), then run `evlet upgrade acme`. After one question it stops the instance's
service if it has one, backs up and migrates every affected instance, then restarts the service.
A development project with no `evlet-NAME.service` simply backs up and migrates. `--to` is
refused, since git picks the version. A failed migration stops there and prints the
`evlet restore` command for each backup.

### Serve a website on its own host

A static or server frontend can have its own host, such as a public website on
`www.example.com` next to the ERP on `erp.example.com`:

```sh
evlet host add acme www.example.com --root site.www
evlet host add acme www.example.com --root site.www --apply
```

`host add` refuses a host that is not a public lowercase name, the primary host, or a root
that is not a static or server frontend of an installed app. The instance needs a domain. Then:

1. It checks the host's DNS like `evlet proxy --check` (with `--ip` or the address saved in
   `deploy/server.json`). When the check fails, nothing is changed.
2. It adds `Host("www.example.com", root="site.www")` to `hosts` in `instances/acme/routes.py`,
   creating the file if needed, and checks that the instance still starts with it. It edits only a
   `hosts = (...)` tuple of `Host(...)` entries without comments; when `routes.py` sets `hosts` any
   other way, it changes nothing and prints the line to add yourself.
3. It writes `deploy/evlet-acme.caddy`, the service unit and `deploy/evlet-global.caddy` again,
   keeping the port of the unit in `deploy/` (or `--port`).
4. It prints the same `sudo` steps as `evlet setup --host`, plus a restart of the service, since the
   instance reads `routes.py` when it starts. `--apply` runs them, each shown first.

`host remove` takes a host out of `routes.py` and rewrites the Caddy file the same way. `host list`
prints the primary host and each sub-host with its root frontend and sign-in realm.

`--live` keeps the host as data instead of in `routes.py`: no restart, and the running instance
serves it within a second once its DNS check passes. `host check`, `host disable` and
`host enable` manage such hosts ([routing.md](routing.md#hosts-from-data)).

With Caddy's on-demand TLS ([routing.md](routing.md#many-instances-on-one-server)) no Caddy file
changes: Caddy asks the instance before it gets a certificate. Then only `routes.py` and a restart
are needed (or `--live`, with neither):

```sh
evlet host add acme www.example.com --root site.www --routes-only
evlet restart acme
```

### Serve an instance behind Caddy

This is a minimal manual setup for one instance on one Linux server. It assumes
a project at `/srv/evlet` made with `evlet setup`, an installed instance `acme`,
and a system user `evlet` that owns the project. Create the administrator while
`domain` is still `None`, then set `domain="app.example.com"` in
`instances/acme/config.py`.

Keep the server on loopback. Caddy is the only public listener. `evlet serve` bound beyond
loopback (`--host 0.0.0.0`) speaks plain HTTP and prints a warning at startup: passwords,
cookies and two-step secrets would cross the network unencrypted. Use it only when an HTTPS proxy
in front is the only way in, or pass `--ssl-certfile` and `--ssl-keyfile` to serve HTTPS
directly. `::1` counts as loopback like `127.0.0.1`. Save this as
`/etc/systemd/system/evlet-acme.service`:

```ini
[Unit]
Description=Evlet instance acme
After=network.target

[Service]
User=evlet
Group=evlet
WorkingDirectory=/srv/evlet
ExecStart=/srv/evlet/.venv/bin/python -P -m evlet serve acme --jobs --project /srv/evlet --host 127.0.0.1 --port 8000
Restart=on-failure
UMask=0077
EnvironmentFile=-/etc/evlet/acme.env
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ProtectHome=read-only
ReadWritePaths=/srv/evlet/instances/acme

[Install]
WantedBy=multi-user.target
```

The unit that `evlet setup --host` and `evlet proxy` write carries the same sandboxing
(`ProtectHome` only when the project is outside `/home`), and their Caddy and nginx sites
send `Strict-Transport-Security: max-age=31536000`. Create the instance before you enable the unit:
systemd refuses to start it when a `ReadWritePaths` directory does not exist. With `ProtectHome`, the
service account's home is read-only, so a cache an app writes there (such as WeasyPrint's font cache in
`~/.cache`) only logs warnings.

`--jobs` runs the short-task queue inside this one process. Run
only one process per instance. Add this site to `/etc/caddy/Caddyfile`:

```text
app.example.com {
    @internal {
        path /_/*
        not path /_/mcp /_/oauth/authorize /_/oauth/token /_/oauth/register /_/oauth/revoke /_/mail/callback /_/mail/continue.js
    }
    respond @internal 404
    reverse_proxy 127.0.0.1:8000
}
```

`evlet proxy acme --caddy` prints this block for your hosts, after a global options block
that turns on `strict_sni_host`. Put that block first in `/etc/caddy/Caddyfile`, or add its
`servers :443 { strict_sni_host on }` lines to the global options block you have.

With a [project endpoint](project-endpoint.md#caddy), skip the block per instance: `evlet proxy --endpoint --caddy`
prints the one-time global options (the admin API on loopback and the endpoint's one on-demand TLS `ask`), and the
endpoint adds every instance's hosts to Caddy through the admin API itself. `evlet proxy NAME --caddy` still prints
an instance's own file, with a note on stderr.

Caddy obtains the certificate and passes the original Host header, which must
match `domain`. Then run:

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now evlet-acme
sudo systemctl reload caddy
```

To apply app changes, stop the service, run `evlet migrate acme --trust` as the
`evlet` user, then start it again. The server does not read forwarded headers,
so every request appears to come from `127.0.0.1`. Login rate limits therefore
count all clients together. Back up `instances/acme/` while the service is
stopped. For several customers routed by Host, see
[Tenants and single-server deployment](tenancy-deployment.md).

## Migrations, lockfiles and recovery

Each app supplies its complete ordered history of existing `Migration` objects.
Use `CreateModel` for new app models and the existing explicit operations for
schema changes. For a model whose table existed before the app adopted migrations, use
`CreateModel(Model, if_missing=True)`, which checks and keeps the existing table
([model-engine.md](model-engine.md#adopting-a-table-made-before-migrations)). Keep published migration schemas frozen. The generated initial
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
`evlet migrate` runs (see docs/app-upgrades.md). Flat apps include their package root; legacy apps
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
[App upgrades](app-upgrades.md) for the supported workflow.

### Back up and restore

An instance keeps four SQLite files in `data/`: `database.sqlite3`, `sessions.sqlite3`,
`logs.sqlite3` and `eva.sqlite3` ([performance.md](performance.md#busy-writing-on-sqlite)).
They are one set.

`evlet backup --instance acme` copies all four into `data/backups/` as
`<time>.sqlite3`, `<time>-sessions.sqlite3`, `<time>-logs.sqlite3` and `<time>-eva.sqlite3`.
`--to DIR` writes them somewhere else. It uses SQLite's online backup API from one read
snapshot of the four files, so the server may keep running. It checks there is room first.

`evlet restore <backup> --instance acme` replaces the four files with a set. Give it the main
file of the set; it finds the others next to it. Stop the server first: restore holds the
instance lock and refuses while the instance is in use. It asks you to type the instance name;
`--yes acme` answers for automation and must name the same instance. The files it replaces are
copied into `data/backups/` first, named `<time>-before-restore`. `apps.lock` is set to what the
restored database says was installed, so run `evlet migrate acme` after restoring an older
backup.

A single-file backup from before 0.4.3, such as one `evlet migrate` wrote, restores too. Its
sessions, logs and Eva are still inside it, so restore clears the other three files and says to
run `evlet migrate acme`, which moves them out again before you serve.

Backups hold only the database unless you add `--with-files`, which also writes
`<time>-files.tar.gz`: the instance's `files/` folder (uploaded attachments), readable by its
owner only (mode 0600), symbolic links left out, with the instance's `sites/` folder. Without
`--with-files`, an instance with [sites](sites.md) gets `<time>-sites.tar.gz`, its `sites/` folder
alone. Restore either by extracting it into `instances/<name>/` with the server stopped; `evlet
restore` leaves both folders as they are. `evlet backup` never copies `secret.key`; it prints
a reminder after every backup. Without that key a restored database cannot open its saved
connector, mailbox and two-step secrets, so keep a copy of it, and of the app sources, stored
apart from the database backups (whoever holds both can read those secrets).
Tools that remove or reset an instance can list the set with `evlet.writes.data_files(path)`.
Do not remove app source used by an instance. Calendar `@cron` schedules reconcile
changes while preserving operator-disabled state and history. Changing a legacy
interval schedule's task, payload or interval needs a later explicit
schedule-update API; unchanged schedules retain their due time and activation.

### Lifecycle core

The lifecycle commands are thin wrappers over `evlet/cli/core.py`, so a caller without a terminal (such as a later
project endpoint) runs the same code as the CLI. The module is internal: it is not exported from `evlet` and may
change within 0.4.x. Every function takes the project root first and returns an `Outcome`; none reads stdin or
writes stdout.

| Function | Command |
| --- | --- |
| `install_app(root, instance, app, *, trust, confirm, hosts='offer', ask, out)` | `evlet install` (`hosts`: `'offer'`, `'take'` for `--yes`, `'skip'` for `--no-host`) |
| `migrate(root, instance, *, trust, confirm, recompute_posted, allow_destructive, allow_maintenance, out)` | `evlet migrate` |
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
| `instance_delete(root, name, *, yes, confirm, out)` | the project tool `instance_delete`: moves the stopped instance's folder to `.evlet/deleted/<name>-<time>/` |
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
starts and ends ([project endpoint](project-endpoint.md#the-operation-log)); `backup_list`, `migration_plan`,
`host_list` and `host_check` only read and are not logged.

## Schedules

```python
from evlet import AppDefinition, Schedule, Task


def refresh(tx, context, payload):
    pass  # Use the existing transaction API for short, bounded work.

app = AppDefinition(
    tasks=(Task("notes_refresh", refresh),),
    schedules=(Schedule("notes_hourly", "notes_refresh", every=3600),),
)
```

Schedule registration does not execute jobs. `dev` or `serve --jobs` runs the
existing queue and scheduler. System tasks are trusted; user-initiated actions and
jobs retain the existing account, row and field checks. See the jobs guide for
lease, retry and external-effect limits.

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
