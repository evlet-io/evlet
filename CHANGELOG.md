# Changelog

Evlet is pre-1.0 and not production ready. From 0.3, a public name or argument that is
removed or changed keeps working with a `DeprecationWarning` for at least one minor release
first ([API stability](docs/reference/api-stability.md)). The notes below say what to change.

## 0.7.0 (unreleased)

0.7 takes the browser out of the models: a model keeps its fields, validations, events, APIs, states and permissions,
and the screens a business needs are pages of their own ([Custom pages](docs/guides/custom-pages.md)). Values are worked
out on the server, in plain Python ([Calculations](docs/concepts/calculations.md)).

### Upgrading to 0.7.0

- **Model scripts are removed.** `Meta.script`, `Meta.on_open`, `Js`, the field options `on_change=` and `control=`,
  `look=Js(...)`, `tooltip=Js(...)`, and the layout blocks `Main(custom=...)` and `Section(custom=...)` are gone, for
  models and prompts, with the browser's `evlet.Model`. A model or prompt that still names a script fails at start-up.
  Move the behaviour to a page of your own. A fixed `look="warning"` and a text `tooltip=` stay.
- **`Extend` adds only `@validate` checks** ([Extend a model](docs/guides/extend-a-model.md)); its `Meta` takes `model` alone.
- App pages (`evlet.Page`) and their scripts are unchanged.
- **Formulas are removed.** `compute=`, `initial=`, `Meta.calculation_language` and `Meta.numeric_profile` are refused at
  start-up with a message that says what to use. No stored column changes, so this needs no app migration. Replace:

  | Was | Is now |
  | --- | --- |
  | `compute=` | `derived=True`, set in the document's [`derive(self)`](docs/guides/derived-values.md) |
  | `initial=F("link.field")` | `fetch="link.field"` |
  | `initial=` from anything else | `default=`, or a derived value |
  | A value read from other records | `query=` with `stored=False` |
  | `compute=lines.sum("amount")` only to show a footer | `Table(Line, sums=("amount",))` |

- **Field rules are removed.** `applies_when`, `required_when`, `locked_when`, `visible_when`, `visible_if`, `required_if` and
  `read_only_if`, on fields and Tables, become a [`@validate`](docs/guides/validation.md) method. Showing or hiding a field
  belongs to the page. `State.Remark(required_when=)` stays.
- **Conditions stay**, as `F(...)` in `when=`, `available_when=`, a remark's `required_when=` and a measure's `where=`
  ([Conditions](docs/reference/conditions.md)). `evlet.calc` no longer has `parent`, `round`, `when`, `choose`, `least`,
  `greatest`, `absolute` and `safe_divide`.
- **A move asks only for the fields its `ask=` names.** It used to add fields whose rules read the State.
- **`derive()` rounds what it assigns** to the field's scale or its currency's places. Before, too many places was an error.
- **Derived values are visible unless you hide them.** Evlet hid a formula from a role that could not read its inputs. It
  cannot know what `derive()` read: leave such fields out of the role's `read_fields`.
- **Finish `Recompute` migrations on 0.6.** `Recompute` stays importable and its checksum is unchanged, but it no longer
  calculates: a database with rows that has not applied it yet is refused. `evlet migrate --recompute-posted` and
  `migrate(recompute_posted=)` are gone. After changing `derive()`, see
  [Recalculating stored values](docs/reference/migrations.md#recalculating-stored-values).
- **HTTP.** `_calculation`, `calculation`, the plan in `/api/schema`, and the errors `COMPUTED_FIELD_WRITE` and
  `SCHEMA_VERSION_MISMATCH` are gone. A derived value sent by a caller is refused with `DERIVED_FIELD_WRITE`. The
  browser calculates nothing: the screens and your pages ask `POST /api/_draft/{model}` for a preview.
- An `Application` without `auth` does not save models that declare `derive()` over HTTP.
- **Layouts are removed.** A model says what a record is, not how a screen arranges it. The generated record page shows
  the title, the summary strip, every visible field in the order the model declares it, each `Table`, then the related
  records. For anything else write a page of your own ([Custom pages](docs/guides/custom-pages.md)). These fail at
  start-up with a message that says so; delete them, no migration needed:
  - `Meta.layout`, `Meta.cards`, `Meta.summary`, `Meta.side_blocks`, `Meta.focus`, `Meta.open_in`, `Meta.panel`,
    `Meta.panel_summary`, `Meta.list_tabs` and `Meta.list_tab`, for models, rows and prompts.
  - `panel=` on fields and Tables, and `Table(totals=...)`. Totals are derived fields of the record.
  - `Main`, `Section`, `TableSection` and `Html`, which `evlet` no longer exports. `Related` stays for `Meta.relations`
    and now needs `link=`; `Chart` stays for reports and takes no `model`, `link` or `filters`.
- **A record opens on its own page.** The side panel beside a list is gone, with `?open=` addresses. The filter panel stays.
- **List tabs come from the State.** A model without a State has no tabs, and every list opens on All. A list's tab counts
  no longer answer `more`.
- **Controls no longer edits form layouts and list views.** Ones saved before are ignored and stay in the database.
  Labels, rules, options, instance fields and naming work as before.
- **HTTP.** `/api/schema` has no `layout`, `record_layout`, `panel`, `cards`, `focus`, `open_in`, `summary` or
  `side_blocks`; `list_tabs` is `{"field": ...}`.
- Run `evlet migrate` on every instance: framework step `0025_no_calculation_versions` drops the table of formula versions.

### Added

- **`Table(sums=("amount",))`** names the columns whose sum shows at the foot of the table and on its section rows.
- **A hosting service that edits a customer's website.** `hosted_site_read`, `hosted_site_write`, `hosted_site_publish` and
  `hosted_site_rollback` work on a production project's instance while its setting `sites.hosting` is on.
  `instance_provision` turns it on for the instances it makes; it is off everywhere else, and the instance's admin can
  turn it off. See [A customer's instance](docs/operations/project-endpoint.md#a-customers-instance).
- **Assistants on a portal.** `Frontend(assistants="/connect")` lets a portal's people connect an AI assistant on the portal's
  own host, with the services of its API scopes as named tools. See
  [Assistants on a portal](docs/guides/mcp-clients.md#assistants-on-a-portal).
- **`@api(readonly=True)`** for a POST service that changes nothing in this instance but asks another system to. It holds no
  write lock, so a slow answer never holds up a save.

## 0.6.1 (29-12-2026)

Evlet Cloud's changes: customers' instances in one operation, kept apart from each other. Apps need no change, except as
noted for shared hosting below. Raise the pin to `evlet>=0.6.1,<0.7` only if you use what is added here.

### Added

- **A customer's instance in one operation.** On a production project, `instance_provision` creates an instance with its
  public host, installs apps the server's owner put in `apps/`, starts it and publishes a first website, which
  may call the public endpoints those apps offer in an `ApiScope`;
  `instance_signin_link` signs its owner in once to choose a password. Its visitors are counted by their own address, not
  the proxy's, for the limits on sign-in and public endpoints. A project that only signed requests can reach may
  switch to production without two-step sign-in. See [A customer's instance](docs/operations/project-endpoint.md#a-customers-instance).
- **Customers kept apart in shared hosting.** On Linux 6.12 or later, the project endpoint runs each instance of a shared
  project in production inside a sandbox: it reaches only its own data, port and processes, and the outside only on web, mail
  and DNS ports. See [Keeping customers apart](docs/operations/production.md#keeping-customers-apart). An app that connects to
  another port, a Unix socket or a service on the same server stops working there. An instance of a shared project that has no
  `secret.key` yet needs one before it can save its first secret; new instances get it when they are made.

### Fixed

- **Archives under a server agent.** An instance archived through its project's endpoint went to `~/evlet-archives`, where the
  agent's `archives_list` did not see it. It now goes to the agent's `<root>/evlet-archives`, as documented. Instances archived
  before this stay where they are: move their folders from `~/evlet-archives` to `<root>/evlet-archives` to see them again.

## 0.6.0 (28-12-2026)

0.6 adds a third level above projects: the server agent ([Agent, project and instance](docs/concepts/levels.md)),
and archives in place of every delete. It breaks the 0.5 API freeze on purpose, with the owner's approval
(03-12-2026); the public API snapshot is regenerated on this line. A server without an agent behaves as on 0.5,
except that removing an instance now archives it.

### Upgrading to 0.6.0

- **Raise the Evlet pin** from `evlet>=0.5.0,<0.6` to `evlet>=0.6.0,<0.7`. New apps from `evlet app` and the bundled
  examples pin `evlet>=0.6.0,<0.7`.
- **`instance_delete` is gone from the project endpoint.** Use `instance_archive` (stop, final backup, move to the
  archives) and `instance_unarchive` (bring it back by archive id). Both are operate tools now, so they are there in
  production too, and both always ask for the owner's approval. MCP clients and scripts that called `instance_delete`
  call `instance_archive` instead; `never_ask` cannot list them.
- **`.evlet/deleted/` is no longer written.** Instances deleted before 0.6 stay in `<project>/.evlet/deleted/`.
  To keep one as an archive, move its folder back to `instances/<name>` and run `evlet instance --archive <name>`;
  or remove the folder yourself when you no longer need it.
- **Archives live in `~/evlet-archives/`** of the user that runs Evlet, or in `EVLET_ARCHIVES`. They count against the
  disk and are never pruned: `evlet archives trash ID` is the only permanent removal.
- The lifecycle core's `instance_delete(root, name, ...)` is replaced by `instance_archive(root, name, ...)` and
  `instance_unarchive(root, archive, ...)`.
- `AppDefinition` takes a new keyword, `proprietary=False`, and `[tool.evlet]` a new option, `proprietary`. Nothing
  changes for an app that sets neither.
- `[tool.evlet] proprietary` must be `true` or `false`; any other value is refused when the app is read.
- Run `evlet migrate` on every instance after the upgrade: framework step `0023_cloud_origin` rebuilds the tool-call
  log (rows and ids are kept) and `0024_key_expiry` adds the API keys' expiry. The server agent's and project
  endpoints' own databases take both when they start.
- To put existing projects under an agent, move each project folder into `<agent root>/projects/`. Its endpoint
  moves to the port range the agent gives it; stop and disable its own `evlet-project` unit, remove its
  `evlet-project.caddy` and `evlet-global.caddy` imports from the Caddyfile, then run `evlet agent setup --host ...
  --apply`, which installs the agent's global options. Give a copied project a new id in `project.json` first.

### Added

- **The server agent** ([The server agent](docs/operations/server-agent.md)). `evlet agent setup` makes an agent
  folder (`/srv/evlet` by default) with `agent.json` and `agent.sqlite3`, and on a server its one systemd unit and
  Caddy site. `evlet agent` serves it: it finds projects in `<root>/projects/`, gives each a range of 100 ports, and
  runs each project's endpoint as a child that restarts after a crash. The owner signs in with a user id and password
  (two-step optional, warned about on a public host); `evlet agent password set|reset|off`, `evlet agent sessions`
  and `evlet agent link` work on the server shell only. Tools: `agent_status`, `operation_log`, `operation_status`.
  `evlet agent remove` keeps the projects and archives the agent's own files.
- **The agent owns Caddy** ([Caddy under the agent](docs/operations/server-agent.md#caddy)). Caddy's one on-demand
  TLS ask points at the agent, and its admin API moves to a Unix socket only the agent's user can open
  (`unix//run/evlet/caddy-admin.sock`). Project endpoints under an agent send their route objects to the agent, which
  pushes them only when every hostname belongs to that project, every upstream is in its port range and the route
  holds only Evlet's handlers. The agent routes each project's endpoint host itself, so several projects with public
  hosts share one server. A project under an agent installs no unit, Caddy file or global block of its own.
- **API tokens and Evlet Cloud signing keys on the agent** ([Signed requests](docs/operations/server-agent.md#signed-requests)).
  `evlet agent token create|list|revoke` makes the framework's `evk_` API keys for the owner, with an optional
  `--expires`. `evlet agent keys add|list|revoke` and `evlet agent setup --pub-key ed25519:...` trust Ed25519 public
  keys: requests signed with `Authorization: EvletSig <JWS>` (aud, htm, htu, body hash, 60-second lifetime, one-time
  jti) run as the owner through the Tool Engine with the new origin `cloud`, on the agent and on its projects'
  endpoints (the keys flow into `trusted_keys` in each `.evlet/endpoint.json`). `GET /_/agent/identity` answers the
  agent's own public key (`agent.key`). New agent tools: `credentials_list`, `credential_revoke`.
- **Project tools on the agent** ([The agent's tools](docs/operations/server-agent.md#the-agents-tools)):
  `project_create` (blank or from the allowed Git `sources`, with a first instance), `project_start`, `project_stop`
  (kept across agent restarts), `project_restart`, `archives_list`, `project_archive` and `project_unarchive` (the
  archives of this release; both always ask), `evlet_versions`, and `agent_upgrade_plan` / `agent_upgrade`, which
  always ask. A server set up with `evlet agent setup --hosting shared` puts every project in shared-hosting mode. The operation log records Cloud's operations with the origin `cloud`.
- **API keys can expire.** `evlet_api_keys.expires_at` (framework step `0024_key_expiry`) and `LocalAuth.create_key(...,
  expires_at=...)`; an expired key gets 401. Keys made in Controls and Settings still never expire.
- **Tool log origin `cloud`.** Framework step `0023_cloud_origin` rebuilds `evlet_tool_calls` in its own file so its
  origin check allows `cloud`, keeping rows, ids and the id counter. Evlet Cloud may answer approvals of its own
  calls only.
- The project endpoint's control channel answers `GET /_/project/status` (the agent reads a project through it), and
  `.evlet/endpoint.json` can hold the port range an agent gave the project (`ports`, `agent`).
- **Custom apps** ([Custom apps](docs/guides/custom-apps.md)). An instance can hold apps of its own in
  `instances/NAME/custom_apps/`; their `apps.lock` entries have `"custom": true`, and Evlet loads them from there
  instead of `apps/`. An admin's MCP client can create, fetch, edit, apply, push and pull them with twelve
  `custom_app_*` tools; an apply is approved in Evlet, writes the migration, backs up, restarts the instance and puts
  everything back when it fails. Each can have its own Git repository. In production the server owner allows the tools
  with `Instance(custom_apps=True)`; shared hosting refuses custom apps until its instances are isolated. On the shell: `evlet app NAME --custom INSTANCE`.
- **Archives** ([Archives](docs/operations/archives.md)). One archive root per server. Archiving stops a project or an
  instance, writes a final backup set and moves the folder whole (with `os.rename`; across disks it copies, checks
  every file's SHA-256, then removes the original). Every listing takes ids from inside: an instance's own database,
  a project's `project.json`. A renamed folder still resolves, an `archive.json` that disagrees is shown with a
  warning (the database wins), and an unknown folder is listed and never touched.
- `evlet archives` lists them; `evlet archives restore ID [--to PATH]` brings one back, refusing an existing path or
  an id that is already live; `evlet archives trash ID` removes one for good after you type its id (`--yes ID` for
  automation), writing a line to `trash.log` first. It exists only on the shell.
- `evlet instance --archive NAME` (`--delete NAME` does the same) archives a stopped instance. With its own service and
  Caddy site, it prints the `sudo` steps that remove them; `--apply` runs them.
- `project_status` on the project endpoint lists the instances archived from the project under `archived`.
- `evlet/cli/archives.py`: `root`, `scan`, `find`, `archive_instance`, `archive_project`, `unarchive` and `trash`,
  for the shell commands, the project endpoint and the server agent.
- **Shared-hosting mode.** `evlet project hosting shared` writes `"hosting": "shared"` to `project.json`;
  each instance sets `EVLET_SHARED_HOSTING=1` when it starts (or gets it from its service environment). In the
  mode, connections an instance admin sets up in Controls (SMTP and IMAP connectors, mailboxes and their token
  addresses, the OpenAI connector's address) refuse loopback, private, link-local, metadata and reserved
  addresses, checked on the resolved address each connection uses. `config.py` settings stay allowed. Off by
  default ([Shared hosting](docs/operations/production.md#shared-hosting)).
- **Portable export and import.** `evlet export [--instance NAME] [--out FILE.zip] [--with-secret-key]` writes a
  project, or one instance with the apps it needs, to one zip: `project.json`, the app sources, each instance's
  `config.py`, `routes.py`, `apps.lock`, its four database files from one online snapshot (as `evlet backup`
  takes them), `files/`, `sites/` and its own apps in `custom_apps/` (without drafts), and a `manifest.json` with
  the SHA-256 of every member. `.venv`, builds,
  `node_modules`, `__pycache__`, `data/backups/`, `project.db`, `.evlet/` and the management tokens never go in;
  `secret.key` only with `--with-secret-key`, and the command warns what does not open without it.
  `evlet import FILE.zip [DIRECTORY] [--new-ids] [--trust]` checks every member against the manifest, refuses ids
  already live next to the new folder unless `--new-ids`, makes the project's `.venv` as `evlet setup` does,
  builds the apps and moves the project into place ([Export and import a project](docs/operations/export.md)).
- **Only your own apps leave.** Export refuses, naming the apps, when an app in scope is proprietary: declared
  with `[tool.evlet] proprietary = true` or `AppDefinition(..., proprietary=True)`, or installed from a source that
  starts with one of the `protected_sources` in `.evlet/endpoint.json` (the server agent writes them there from
  `agent.json`). On a server with shell access the check is a courtesy only.
- **`export_create`**, a project tool (operate tier) that always asks, runs the same export and check, and answers
  a download link (`/_/project/download/<token>`) valid for one hour.
- **Custom pages** ([Custom pages](docs/guides/custom-pages.md)), the first step to headless Evlet. `/assets/evlet-client.js`
  is a public browser client for pages an app writes itself, in any framework or none: one file (about 4 KB compressed) at a
  stable address, with sign-in, records, moves, actions, prompts, typed errors, previews (`evlet.preview`) and live
  updates (`evlet.watch`). The Playground's Quotes page (`/quotes`) is written on it, over a model with no screen settings.
- `POST /api/_draft/{model}` is documented in the [HTTP API](docs/reference/http-api.md#previewing-a-draft).

### Changed

- **The project endpoint's reusable parts are shared.** The Application over a credentials-and-log database, the one
  running operation, the operation log (`oplog.Log`, over any database file), the process supervisor
  (`ProcessSupervisor`) and the loopback control channel moved into `evlet/cli/operating.py` and base classes, so the
  server agent builds on the same code. The endpoint behaves exactly as before.
- An instance whose apps did not change no longer rewrites `.evlet/current.json` when it starts, so a user who may
  only read the project's code can run it.

### Fixed

- Moving a side table into its own file (`0010_split_files`) placed the file name inside a quoted table name, as
  `ALTER TABLE ... RENAME` stores it, and failed.
- A preview or save with a value its field refuses (`12x` half typed in a quantity) answered 500 when `derive()` calculated
  with it. `derive()` now reads such a value as `None`, and the answer names the field.
- Signing in from `/login?next=...` returns to a page an app mounts (`Frontend(path="/quotes")`), not only to Controls.

### Docs

- New concept page, [Agent, project and instance](docs/concepts/levels.md): the three levels in one table, what each
  runs, owns and never touches.

## 0.5.2 (02-12-2026)

UI polish the owner asked for on 02-12-2026, and one owner-approved addition during the 0.5 freeze:
standard filters. The API snapshot (`tests/fixtures/public-api.json`) changes only by the new
`standard_filter=False` keyword on `Field` and the field types that show its signature (`Boolean`, `Date`,
`DateTime`, `Tags`, `Time`). It also ships a second owner-approved change to the frozen API (02-12-2026): an
app can offer its own tools to Eva only or to MCP clients only (`@api(..., tool='eva'|'mcp')`). Nothing was
renamed or removed.

### Upgrading to 0.5.2

- Nothing to change. Apps pinned to `evlet>=0.5.0,<0.6` pick it up. `@api(..., tool=True)` keeps offering a
  service to Eva and MCP clients alike.

### Added

- **Standard filters.** A field keyword, `standard_filter=True`, shows the field as a small input in the
  list's filter row (a record picker, choice list, date picker, text box or checkbox),
  so people filter by it without opening the filter panel. They sit first in the filter row above the
  columns, before the other filters' chips, on one line that ends in "+N more" (opening the filter panel)
  when they do not fit; a phone shows two items at most. A value is one filter row: equals for a Link,
  number, the choice for a Select, a from–to range for a date, like for text, yes for a Boolean. The input
  shows it (no extra chip); it counts on the Filter button, goes in `?f=` and combines with the other filters. The Related dialog shows them too. The
  Playground marks Project's customer and start date and Invoice's status.
- **Tools for Eva only or MCP only.** `@api(..., tool=...)` (and `Endpoint(tool=...)`) now also takes `'eva'` or
  `'mcp'`. A `tool='eva'` service is listed and callable for Eva's chats and scheduled tasks only; a `tool='mcp'`
  service for MCP clients only. `list_services` lists only the services offered to the calling origin, each with
  `offered_to`, and `call_service` refuses another origin with 403 and the reason, written to the Tool log as
  `denied`. `/api/_services/<name>` is unaffected. Any other value raises `ValueError`; public endpoints still can't
  be tools, and the built-in tools have no such option
  ([Which AI entry point may use a service](docs/reference/tools.md#which-ai-entry-point-may-use-a-service)).
  The Playground offers `playground.project_digest` to MCP clients only.

### Changed (filters and checkboxes)

- **The filter panel lists every field.** Instead of adding one filter row at a time, the panel lists
  every field the role can filter on, in the model's order and then each child table's, each with its
  condition and value input ready; a **Find a field** box narrows them. Only fields with a value filter.
  Each field starts with a default condition by type: equals for a Link, number or currency, the choice
  for a Select, between for a date or date-time (date-times gain between), like for text, and Any until
  chosen for a checkbox.
- **Checkboxes at rest are toggles.** A Boolean in a Table cell and a list cell now shows the same switch
  as the form, read only, instead of Yes or No text.

### Changed

- **Collapse the sidebar from its border line.** A click anywhere on the line between the sidebar and the page
  collapses or expands it. The pointer shows a left-right arrow there and the line darkens a little. The round
  edge button and `[` work as before and stay the keyboard's way.
- **Related as badges with a dialog.** The record page's Related section sits below the record's card with no frame
  or rules and a little space above it, is always open, and shows one badge per relation with its count; the inline table per relation is gone. A badge opens a dialog with that relation's
  records: a search box, twenty a page with a pager, wide columns scrolling sideways, rows that open their record,
  **Go to list** for the filtered list, and **New** (when the role can create) with the Link filled in. Counts
  and rows come from the same authenticated routes as before; the search uses the list route with the same Link
  condition. A declared `Related` layout block is unchanged.

## 0.5.1 (02-12-2026)

One addition during the 0.5 feature freeze: app pages inside the desk. The owner approved it on 02-12-2026 as an
exception to the freeze, because the Atlas app is blocked on it. Nothing else changes, and no public name was renamed
or removed.

### Upgrading to 0.5.1

- Nothing to change. Apps pinned to `evlet>=0.5.0,<0.6` pick it up.

### Added

- **App pages inside the desk.** `Page(name, script, title, icon=, roles=)` (in `pages.py` of a flat app, or
  `AppDefinition(pages=...)`) draws an app's own page in the desk's main area at `/app/_page/<app>.<name>[/<item>]`,
  with the sidebar, top bar and breadcrumb around it. Its script is served beside the model scripts and gets a small
  frozen `page` object whose calls go through the desk's API client, so every call is checked as for any screen
  ([App pages](docs/reference/ui-shell.md#app-pages)). The schema lists the pages a role may open under `pages`;
  portal roles never see them. A build stops when a page's script is missing, leaves the app or a page is declared
  twice. New flat apps list `pages` among the areas in `setup.py`.
- Public API: `evlet.Page` is new, and `AppDefinition` takes `pages: tuple = ()` as its last field.

## 0.5.0 (01-12-2026)

Evlet 0.5.0 starts the feature freeze ([Version plan](docs/reference/api-stability.md#version-plan)). From here on,
0.5.x releases are fixes, polish, performance and documentation only, and the app-facing list
(`tests/fixtures/public-api.json`) changes only for a fix, or for a gap an app is actually blocked on, each approved
by the owner. The list now also pins the `evlet` command names and the migration operation names.

0.4.22 and 0.4.23 were never published to PyPI. Their changes ship in 0.5.0, so an app moving from 0.4.21 reads this
whole section and the 0.4.22 section below it.

### Upgrading to 0.5.0

- **Raise the Evlet pin** from `evlet>=0.4.0,<0.5` to `evlet>=0.5.0,<0.6`. No public name was renamed or removed
  in this release. New apps from `evlet app` and the bundled examples pin `evlet>=0.5.0,<0.6`.
- **Run `evlet migrate <instance>` once per instance.** It applies the new framework steps `0018_instance_id`,
  `0019_hosts`, `0021_sites` and `0022_manage_sites` (details under "Upgrading notes from the 0.4.23 work"
  below); serving refuses until they have run.
- **Deleting a model needs `--allow-destructive`.** A migration with the new `DeleteModel` runs only with
  `evlet migrate <instance> --allow-destructive`, as `DropField` does ([Deleting a model](#deleting-a-model)).
- **Sign-in locks work per username now.** Wrong passwords lock that username for 15 minutes from any address, and a
  client network that keeps failing is blocked for an hour; the per-network limit and the account-wide slow-down
  are gone ([Sign-in limits](#sign-in-limits)). Nothing to change; `evlet unblock <instance>` clears every lock and
  block at once.

### Sign-in limits

- **A username is locked, not a pair.** `Security.lockout` wrong passwords (5 by default, 3 to 50 as before) for one
  username within 15 minutes, from any address, lock that username for 15 minutes from the last failure. Other
  people, the instance and the project are not affected. The right password is refused until the lock ends. This
  replaces the limit per username and network.
- **A network that keeps failing is blocked.** 30 failed sign-ins from one client network (an IPv4 address or an
  IPv6 /64) within 15 minutes, across any usernames, block it from signing in for one hour. Successful sign-ins never
  count. This replaces the limit of 100 attempts per network.
- **The account-wide slow-down is gone**: no more one attempt every 10 seconds from new networks after 50 failures,
  and no remembered networks. `evlet.auth` no longer has `ACCOUNT_FAILURES`, `ACCOUNT_SPACING` or `KNOWN_SECONDS`;
  `NETWORK_FAILURES` is now 30, with new `USER_LOCK` and `NETWORK_BLOCK`.
- **`evlet unblock <instance>`** clears every lock and block at once (every row of `evlet_login_limits`, which also
  holds two-step code, single sign-on and assistant counters), prints how many it cleared and writes an audit entry
  as `cli`. Every process sees it at once. Python code calls `evlet.auth.unblock_sign_ins(database, actor)`.
- Upgrading needs nothing. Rows kept under the old keys no longer apply and expire on their own; `evlet unblock` clears them at once.

### Deleting a model

- **New migration operation `DeleteModel("table")`** ([Deleting a model](docs/reference/migrations.md#deleting-a-model)).
  It deletes a model in one step: its table, its `Table` row tables and their indexes, and every framework row
  keyed by its name in all four SQLite files (attachments, Activity, mentions, releases, sequence counters, custom
  fields, Controls overrides and workspace shortcuts, drafts, preferences, user links, jobs, schedules, events,
  mail links, retired fields, prompt tickets). Eva chats and the tool call log keep their rows without the record.
  Attachment files are deleted after the change is saved. Like `DropField` it needs `--allow-destructive`
  (`allow_destructive=True`), and it is refused while the app still defines the model, while a field that is not
  retired links to it, while a Reference holds one of its records, or for an append-only ledger.
- `evlet makemigration` now writes `DeleteModel` for a model removed from an app, with a `# WARNING` note and a
  printed warning that it deletes data, instead of the comment that removing a model is not supported.
- `database.migrate()` and `migrations.migrate()` take `storage=` (the attachment storage) to delete those files
  after the commit; `Applied.files` lists them otherwise.
- Framework tables that hold model names register in `evlet/model_keyed.py`; a guard test fails when a new one is
  not registered.
- Public API: `DeleteModel` is exported from `evlet`.

#### Upgrading

- Nothing to change. An app that kept a retired model registered (for example with `Meta.api = None`) only because
  it could not be removed can now delete the class and add `DeleteModel` (`evlet makemigration` writes it), then run
  `evlet migrate <instance> --allow-destructive`.

### Upgrading notes from the 0.4.23 work

- **Run `evlet migrate <instance>` once per instance.** Framework step `0018_instance_id` adds `evlet_instance`,
  the instance id; serving refuses until it has run, as for any framework step. It writes nothing else.
- **Commit `project.json`.** The first project command you run in an existing project writes it and prints the
  new id once on stderr (`Project id: 01hc1sd9vc1ye`). A clone shares the id on purpose; a fork runs
  `evlet project new-id`.
- **`evlet instance --list` has a third column**, the instance id. A script that split its lines in two by tab
  reads three fields now.
- No renamed names, no app changes. A project with no endpoint behaves as before apart from the ids.
- **A project endpoint is optional.** Nothing changes until you run `evlet setup --endpoint`. With one, the endpoint
  runs the instances: stop and disable their `evlet-<instance>` units (or do not install them) so two processes do
  not serve one instance, and use the portal or the project tools to restart them. While the endpoint runs,
  `evlet restart NAME` and `evlet upgrade` go through it (no `sudo`); with `--service` or `--check`, or when it does
  not answer, they use systemd as before.
- **Project MCP clients see fewer tools in production.** The develop tools (files, apps, migrations, builds, tests,
  instances, Controls overrides, settings, site files) are listed and callable in development only; in production a
  call gets 403 `Not available in production`. Switch with `evlet project mode` on the server, then restart the
  endpoint. In production `app_install`, `app_update_plan`, `app_update`, `evlet_upgrade_plan`, `evlet_upgrade`,
  `backup_restore` and `instance_delete` always ask for the owner's approval; list other tools under `never_ask` in
  `.evlet/endpoint.json` to run them without one. A missing `project.json` counts as production.
- An endpoint writes `instances/<name>/control.key` (the SHA-256 of the instance's management token) and
  `.evlet/control/`; keep both out of version control as you keep `secret.key`. An instance without `control.key`
  answers 404 on `/_/manage/*`, as before.
- **Run `evlet migrate NAME` once.** The framework migration `0019_hosts` adds the `evlet_hosts` and
  `evlet_hosts_version` tables; an instance refuses to serve until it is applied, as with every framework
  step. Applications built on `Application` apply it when they start. Nothing else changes: `routes.py`, its
  restart and its boot-time clash check work as before, and an instance with no hosts from data keeps the
  route table it built at start.
- `evlet.cli.proxy.check` and `server_addresses` keep their names and arguments; the per-host check moved
  to `evlet.hosts.dns_status`, which the new host check job uses too.
- **Run `evlet migrate NAME` once more for sites.** The framework migration `0021_sites` adds the empty
  `evlet_sites` table; serving refuses until it has run. No folder is made until a site is created, and an
  instance without sites serves exactly as before.
- **`evlet backup` may write one more file**, `<time>-sites.tar.gz`, when the instance has sites; with
  `--with-files` the sites go into `<time>-files.tar.gz`. A script that expects exactly the four database
  files in its output should allow it.
- A response that sets its own `Cache-Control` (the web app manifest, the service worker, a site's pages and
  hashed files) no longer also carries the default `no-store`; every other response keeps `no-store`.
- **Run `evlet migrate NAME` once more for site collections.** The framework migration `0022_manage_sites` adds
  `evlet_roles.manage_sites`, the role flag **Manage sites** (off for every role; admin always has it); serving
  refuses until it has run. A site folder named `_site/`
  is now the site's sources: it is published with each release and never served. A site that served files
  from a `_site/` folder before should move them.
- **The Playground's public role reads finished projects** (title, state, start date and progress) for the news
  site's collection. An app that copied the Playground's rules gets the same; remove the `('public', Project)`
  Rule if you don't want it.
- **A release can be published by `system`.** Each time a record that a site's collections read changes, the
  `evlet_site_render` job renders the site again into a new release (note `Pages rendered again from ...`),
  which counts against the newest 10 releases kept.
- **With an endpoint and Caddy, load the base config once.** Run `evlet setup --endpoint --endpoint-host HOST`
  again (it writes `deploy/evlet-global.caddy` with the admin API and the one `ask`), or put the output of
  `evlet proxy --endpoint --caddy` first in your Caddyfile, and reload Caddy. Then the instances' own Caddy files
  are no longer needed. Set `"caddy_admin": null` in `.evlet/endpoint.json` to keep managing Caddy files yourself.
  A project without an endpoint keeps today's `evlet proxy` files, unchanged.
- **Documentation moved.** `docs/` is now `start/`, `concepts/`, `guides/`, `reference/`, `operations/` and
  `internal/`, with a map in `docs/index.md` and an index in `docs/llms.txt`. Links to the old flat pages
  (`docs/cli.md`, `docs/controls.md` and so on) need the new paths; `evlet docs` serves the same pages offline.
- **Controls looks different** and has new section addresses ([Controls](docs/guides/controls.md)); `/controls/permissions`
  opens Roles & permissions on the same role, so old links keep working.

### Added

- **Flat apps declare roles, frontends, API scopes, connectors and print designs.** `roles.py` holds
  `roles = {'pm': 'editor', 'client': 'portal'}`, `frontends.py` its `Frontend` and `ApiScope` objects, `connectors.py`
  its `Connector` objects and `prints.py` its `PrintDesign` classes, as an `AppDefinition` passes them
  ([App layout](docs/reference/app-layout.md)). A flat app's models may then name `portal`, `public` and its own roles in
  `permissions`; a static frontend's `dist` is a folder inside the app. Model actions (`@action(roles=...)`) and reports
  (`roles = (...)`) may name app roles too; the build refuses a role no app declares, naming it. An `AppDefinition`
  passes print designs as `prints=(...)`.
- **New flat apps package every area in their wheel.** The scaffold's `setup.py` lists `workspaces`, `roles`,
  `frontends`, `connectors` and `prints` beside `models`, `reports`, `services` and `migrations`; an existing app that
  keeps one of them as a folder adds its name to the set in its own `setup.py`. The scaffold's `setup.py` also ships
  the non-Python files in the app's folders (a static frontend's `dist`, print assets); an existing flat app copies
  `data_files()` and `package_data` from a new scaffold to ship them.
- **Project and instance ids** ([docs/reference/cli.md](docs/reference/cli.md#project-and-instance-ids)), in the record id format:
  13 lowercase Crockford base32 characters, DNS-label safe, time ordered. The project id lives in `project.json`
  (`{"id", "created", "mode"}`), which `evlet setup` writes; the instance id lives in the instance database and
  survives backups and restores. Ids are made locally, so their uniqueness is not promised; Evlet Cloud is the
  registry and refuses a duplicate.
- **`evlet project`** prints the project id, creation date, mode, endpoint (`none` for now) and each instance with
  its id. `evlet project new-id` gives a fork its own id; `evlet project mode development|production` rewrites only
  the `mode` key (shell only, no HTTP route).
- **A copied instance folder refuses to serve.** When two instances of a project have the same id, the one whose id
  was made for another folder stops at startup and names `evlet instance new-id <name>`, which gives it its own.
- **Controls Overview shows the instance id and project id** to admins on the Controls host.
- **The project endpoint** ([docs/operations/project-endpoint.md](docs/operations/project-endpoint.md)). `evlet setup myproject --endpoint`
  (or `evlet setup --endpoint` in an existing project) makes `.evlet/project.sqlite3` with one owner account and
  serves the endpoint on 127.0.0.1:7999 with a one-time sign-in link; `--endpoint-host project.example.com` prepares
  it behind Caddy over HTTPS as the project's only systemd unit. `evlet endpoint` serves it and runs every instance as
  a child process, restarted with backoff after a crash and stopped around operations that need the instance's
  exclusive lock. The portal at `/` shows the project id and mode, the instances (id, host, version, apps, status,
  health), the operation log with live output and the MCP address, with a button for each operate tool:
  `project_status`, `operation_log`, `operation_status`, `instance_logs`, `instance_restart`, `instance_stop`,
  `instance_start`, `backup_create`, `backup_list`, `backup_restore` (always asks), `app_update_plan`, `app_update`,
  `app_install` (production: only from the `sources` in `project.json`), `evlet_upgrade_plan` and `evlet_upgrade`.
  MCP clients reach the same tools at `/_/mcp`.
- **The operation log.** With an endpoint, every lifecycle command (`install`, `migrate`, `makemigration`, `backup`,
  `restore`, `restart`, `upgrade`, `host add`/`remove`, `app`, `build`, `instance`) appends a start and an end row to
  project.db's append-only operation log, with its origin (`cli`, `portal` or `mcp`), arguments, result, times,
  output and the `apps.lock` before it. `evlet project` prints the endpoint's address and whether it answers.
- **`evlet project mode production` refuses** on a project with an endpoint until the endpoint has a public host and
  the owner has set up two-step sign-in.
- **The project MCP's tiers** ([docs/operations/project-endpoint.md](docs/operations/project-endpoint.md#tiers)). Each project tool is
  `operate` or `develop`; the rule is read from `project.json` on every call. New operate tools `host_add`,
  `host_remove` and `host_check` (hosts from data, through the running instance or its database). New develop tools
  `files_list`, `file_read`, `file_write`, `file_delete` (only `apps/` and an instance's `config.py` and `routes.py`;
  never `.venv`, `.evlet`, `data/`, keys, dot folders or links), `app_create`, `app_fetch`, `makemigration`,
  `migrate`, `build`, `tests_run` (pytest in the project `.venv`, with a time limit and its last 400 lines),
  `instance_create`, `instance_delete` (always asks; the folder moves to `.evlet/deleted/`), `controls_override_set`,
  `settings_set`, `site_files_write`, `site_publish` and `site_rollback`. There is no shell tool. The portal shows a
  Develop card in development only.
- **The management channel** ([docs/operations/project-endpoint.md](docs/operations/project-endpoint.md#the-management-channel)):
  `/_/manage/*` on an instance answers only loopback callers with that instance's token (stored hashed in
  `control.key`), and 404 everywhere else. It serves health, version, `apps.lock`, the id, Controls overrides and
  app settings (writes in development only), hosts from data and site files, never records; writes are audited as
  `project`. The token authenticates nothing else (a test walks every route).
- **Caddy through its admin API, with one TLS ask** ([docs/operations/project-endpoint.md](docs/operations/project-endpoint.md#caddy)).
  A project endpoint with a public host keeps two objects in Caddy's running config, `@id` `evlet-<project id>`
  (each instance's hosts to its port, with the `evlet proxy` refusals) and `evlet-<project id>-tls` (those hosts on
  demand), pushed on start, when an instance starts or stops and when its hosts change, and restored after a
  `caddy reload`. It never touches the rest of the config. A load Caddy refuses is logged and retried with backoff;
  the endpoint keeps running and the portal and `project_status` (`caddy`) show the error. The endpoint's
  `/_/tls-allowed` answers for its own host and every instance's hosts. `caddy_admin` in `.evlet/endpoint.json`
  sets the admin address (loopback only; `null` turns it off).
- **`evlet proxy --endpoint --caddy`** prints the one-time global options for that (admin API on loopback, the
  on-demand `ask` pointing at the endpoint, strict SNI); `evlet setup --endpoint --endpoint-host` writes and installs
  them as `deploy/evlet-global.caddy`.
- **`GET /_/manage/hosts/served` on every instance the endpoint runs** (its management channel): the hosts it
  serves now, from the route table that answers `/_/tls-allowed`, which the endpoint's Caddy push reads.

- **Hosts from data, served without a restart** ([docs/guides/hosts-and-realms.md](docs/guides/hosts-and-realms.md#hosts-from-data)). A
  sub-host can be a row of `evlet_hosts` (host, target frontend, status `pending`/`active`/`disabled`, the
  last DNS check and its error) instead of a `Host(...)` in `routes.py`. Each request reads a version row in
  the same statement as the Controls config version (no extra statement) and, when it moved, swaps in a
  rebuilt route table with `LocalAuth`'s origins and realms, so a host added by the CLI, Controls or another
  process is served from the next request. A host starts
  pending and becomes active once its DNS points here (the `evlet proxy --check` logic, run every minute
  by the framework job `evlet_host_check` on pending hosts). Only active hosts get 200 from
  `/_/tls-allowed`. `routes.py` wins a clash; a row the table can't serve is skipped and listed under
  Needs attention, never failing the boot. Changes are audited (area Hosts).
- **`evlet host add --live`, `evlet host check`, `evlet host disable` and `evlet host enable`**; `evlet host
  remove` and `evlet host list` cover hosts from data too. `evlet proxy` and the Caddy files `evlet host`
  writes include active hosts from data; `--apply` reloads Caddy without restarting the service.
- **Controls, Routing: Hosts from data** for admins (add, check, disable, enable, remove), with
  `/api/_controls/routing/hosts`.
- `evlet.hosts`: `list_hosts`, `add_host`, `remove_host`, `set_host_status` and `check_hosts` (the API the
  CLI and Controls use), and `evlet.routing.with_hosts` / `target_error`.
- **Instance sites** ([docs/guides/sites.md](docs/guides/sites.md)): public websites an instance keeps itself, with no app
  package. A row of `evlet_sites` (routing `app`/`pages`, CSP connect origins, public API scopes, current
  release, limits) and a folder `instances/<name>/sites/<site>/` with a `draft/` and immutable
  `releases/<id>/`. Files go through `evlet.sites.SiteStore`: validated relative paths, the static type
  allowlist, no dotfiles or links, and per-file, per-site and file-count limits (10 MiB, 100 MiB, 5000 by
  default). Publishing copies the draft into a complete release folder, then switches the site's
  `current_release` column with the hosts version bump, so every process serves it within a second;
  rollback switches it back; the newest 10 releases are kept. A site is served only on an active host from
  data whose target is its name, never on the primary or another host: pages get an `ETag` with `no-cache`
  and `304` on `If-None-Match`, files with a content hash in their name `max-age=31536000, immutable`,
  everything else `no-store`. Changes are audited (area Sites).
- **`evlet sites`** `list`, `create`, `set`, `delete`, `files`, `put` (a file or a folder), `rm`, `publish`,
  `rollback` and `releases`; `evlet host add NAME HOST --root SITE --live` serves a site.
- `evlet.sites`: `create_site`, `update_site`, `get_site`, `list_sites`, `delete_site`, `write_file`,
  `write_files`, `delete_file`, `list_files`, `read_file`, `publish`, `rollback` and `list_releases`;
  `RouteTable.api_scopes()` lists the API scope ids a site may name.
- **Site collections** ([docs/guides/sites.md](docs/guides/sites.md#collections)): `_site/collections.json` in a site's draft
  declares pages, an index page and a JSON file made from a model's records (filter, order, limit, fields,
  `page` paths such as `/blog/{slug}.html`). They are rendered into the release at publish, reading as the
  `public` role through the list route's own permission machinery, so only fields the public role reads can
  appear, and a filter or order on another field refuses the publish. The debounced framework job
  `evlet_site_render` renders a site again 10 seconds after a model it reads changes, from the current
  release's own files (never the draft), into a new release; nothing is published when the pages come out the
  same, and a render never undoes a publish or rollback made meanwhile. `evlet.sites.rerender` and
  `manages_sites`.
- **Templates** (`evlet.templates`): a logic-less renderer, standard library only: `{{field}}` (escaped, dotted
  names into nested data), `{{#each}}`, `{{#if}}`, `{{else}}`, `{{> partial}}` and comments. No expressions,
  calls, attribute access or raw output, and bounded size, nesting, partial depth, steps and output.
- **Manage sites** ([docs/guides/controls.md](docs/guides/controls.md#manage-sites)): a Controls role flag (Roles & permissions,
  `PATCH /api/_controls/roles/<id>` `{"manage_sites": true}`), always on for admin, never for portal roles.
  It gives the `/api/_sites` routes and the instance MCP and Eva site tools `site_list`, `site_files_list`,
  `site_file_read`, `site_files_write`, `site_publish` and `site_rollback` ([docs/reference/tools.md](docs/reference/tools.md#site-tools));
  publish and rollback are approved in Evlet. Everyone else gets 403, and the tools are not listed for them.
- The Playground's news site lists finished projects from a collection (`/projects/`, `/data/projects.json`).
- **A smaller project portal page.** The portal loads only the components it uses: 182 KB instead of 459 KB of
  scripts and styles (47 KB instead of 136 KB gzipped). The desk loads the same code in two script files instead
  of four (7 KB less with brotli); every page looks and behaves as before.
- **A smaller first page for the desk.** Docs, Eva, Reports, Settings and the workspace editor load on first use
  instead of with the first page: 732 KB instead of 860 KB of scripts and styles (222 KB instead of 258 KB gzipped).
  The desk fetches them while the browser is idle after sign-in, so they still open at once, and the service worker
  keeps them for offline use like the rest of the build. A slow connection shows a loading line until the page arrives.
- The PWA icons are re-encoded losslessly (the same pixels, 17 KB smaller in all), and four CSS selectors that no
  screen produces are gone. No app changes.
- **A short list page is its own total.** `GET /api/{model}` and `Context.list` skip the count when the page is
  shorter than its limit, so a search with few matches scans the table once. Totals stay exact.
- **Controls is rebuilt** on the Evlet stylesheet and components, with its own theme
  (`controls/theme.css`: token overrides on `<html class="ev-controls">`): a teal system accent, cooler
  greys, square cards, a graphite system strip and section rail in light and dark, 36 px table rows and
  monospace for ids, keys, hosts and releases ([Controls](docs/guides/controls.md#layout-and-look)).
- The **system strip** names the instance and host, the project's Production or Development mode, the
  instance and project ids (with copy), the Evlet and config versions and the Needs attention count, and
  has **Jump to** (Ctrl or Cmd K), the theme and Back to app. The **section rail** groups People & access,
  Configuration, Infrastructure, AI & integrations, Audit & logs and System, with counts, and is a menu at
  phone width. The overlapping initials at its foot are fixed.
- **Roles & permissions** is one page: role tabs with user counts, the role's flags and the permissions
  matrix, which gains an Actions column, marks each changed cell and moves between boxes with the arrow
  keys. `/controls/permissions` opens it on the same role.
- The change bar sits on the graphite shell; Review shows each change as a diff, and Ctrl or Cmd S saves.
- New pages: **Needs attention**, **Settings** (every setting, its file value and the one in use, with
  reset), **Sites** (releases, publish and roll back over `/api/_sites`, which need Manage sites),
  **Proxy & TLS** (DNS, certificates and the proxy config, read only), **Backups** and **System** (read
  only, with the server-shell commands). Apps & models, AI & MCP and Connectors & email show their
  pages as tabs.
- `GET /api/_controls/system` (new, read only) lists the runtime, the framework migration steps and the
  backup sets in `data/backups`. Backing up, migrating and restoring stay server-shell commands; there is
  no route that runs them. The Controls state adds `instance.mode` from `project.json`.

### Fixed

Found in review before release; each has a test.

- `app_update_plan` and `evlet_upgrade_plan` fetch and run new code, yet were read tools that an MCP client ran without
  approval, even in production. They are changes now and always ask in production.
- A missing `project.json` no longer unlocks the develop tools or the management channel's development writes.
- The endpoint's supervisor kept restarting crashed instances only until one start failed (no processes or files
  left); the watcher thread then ended. A failed start is logged and tried again after the backoff.
- `instance_delete` refuses an instance a server or another command is using, instead of moving its live database.
- A failed `app_update` rollback still starts the instance again.
- One failed database read (a locked database, an I/O error) no longer stops a process from following hosts added,
  disabled or removed from data until it restarts.
- A host that moved from a restarting instance to a running one is routed by Caddy to the running one.
- A site collection skips a record whose page path would be too long or inside `_site/`; such a page made every later
  re-render of the site fail. Rendering stops as soon as the pages pass the site's file or size limit, instead of
  holding them all in memory first.
- `evlet sites publish` and `rollback` render with Controls' overrides and settings, as the server's render job does.
- **`evlet serve` logs tracebacks, and CLI errors name files, with the app's own paths** instead of the
  `.evlet/builds/` copies, as `evlet dev` already did. HTTP error responses still carry no paths.
- **A record's name or number shows once.** While this person can edit it, it stays in the form and a side panel's
  subtitle does not repeat it; read only or locked by its state, the header shows it and the form leaves it out.

### Internal

- `evlet.services.Endpoint` has two optional hooks the Tool Engine reads: `available()` (a reason it may not run now:
  left out of `list_services`, 403 on a call) and `ask(arguments)` (always, never, or the usual approval). `@api` does
  not set them; the project endpoint does.
- The lifecycle core gains `instance_delete` and `tests_run`.
- **A lifecycle core.** `evlet/cli/core.py` holds what `evlet install`, `migrate`, `makemigration`, `backup`,
  `restore`, `restart`, `upgrade`, `host`, `app`, `build` and `instance` do, as functions that take confirmation
  as an argument, never read stdin or print, and return an `Outcome` with the steps, the printed lines, the backup
  and the `apps.lock` state before and after ([docs/internal/architecture.md](docs/internal/architecture.md#lifecycle-core)). The commands call it, so
  their output, prompts, flags and exit codes are unchanged. It is internal and not exported.
- **The core updates apps from Git.** `app_update_plan` and `app_update` update an installed app from its recorded
  Git source to a tag, branch or commit (plan, backup, stop, migrate, start, health check, restore on failure), and
  `upgrade_evlet(..., supervised=True)` upgrades instances the endpoint runs without any systemd unit.
- Model build steps are wired by direct reference (`evlet.models.BuildSteps`), not a string registry.
- The tests are rebuilt for speed (about 90 s, parallel with `pytest-xdist`; plan in `docs/internal/testing.md`),
  and comments and docstrings are short and plain. `requirements-dev.lock` adds `pytest-xdist`, `coverage` and
  `twine`.
- `scripts/release.py` builds, checks, tags and uploads a release in one command ([Publish a release](docs/internal/contributing.md#publish-a-release)).

## 0.4.22 (26-11-2026, not published separately; ships in 0.5.0)

### Upgrading to 0.4.22

- **No migrations, no renamed public names; apps keep working.** Everything below is opt-in: a model without
  `Meta.importable`, a field without `remember=True` and a report without `trusted`, a Ref or callable `unit`, or
  `report=` on a column behave as in 0.4.21.
- **`evlet.periods.set_lock` is now the public API** `set_lock(context, model, scope_id, date, reason)`. The 0.4.21
  internal form `set_lock(connection, scope_key, date, actor)` still works with a `DeprecationWarning`; code that
  wrote locks that way calls the new form, or `evlet.periods.save_lock` (its new name) for the raw write.
- **A report's print runs `run()` as trusted code**, as its page and export always did, so a report printed through
  a print design reads a `Meta.api = None` model the same way on screen and on paper.
- **Reverse proxies.** `/api/<model>/import` and `/api/<model>/import/check` take bodies up to 4 MiB. `evlet proxy`
  writes the nginx location for them; regenerate an nginx file written by an earlier version, or raise
  `client_max_body_size` for those paths by hand. Caddy needs no change.
- **Field arguments.** `Field` takes `remember=False` and `Column` takes `report` and `filters` after `source`;
  positional callers are unaffected (`Column` keeps its first seven positions). `tests/fixtures/public-api.json`
  records the new signatures, `evlet.trusted` and `evlet.periods`.

### Added

- **Period locks from code.** `evlet.periods.lock_date(context, model, scope_id=None)` reads the lock that applies
  (the later of the instance lock and the scope record's), and `evlet.periods.set_lock(context, model, scope_id,
  date, reason)` sets one from trusted code with the Periods page's rules: it writes the same lock and audit row
  (the reason follows the detail), refuses a caller served over HTTP, and only an admin moves a lock earlier or
  opens it. `evlet.periods` is exported from `evlet`. The Playground's **Close invoices** prompt uses it
  ([docs/model-engine.md](docs/model-engine.md#reading-and-setting-locks-from-code)).
- **Trusted reads in reports.** `Report.trusted = True` gives `run()` a read-only transaction session,
  `self.context.session`, that reads ledgers and other models the runner's own rules close to them; the report's
  roles still decide who runs it. `evlet.trusted()` (from `evlet.permissions`) is exported for app code a request
  calls. The Playground's **Points by customer** reads the points ledger this way
  ([docs/reports.md](docs/reports.md#trusted-reads)).
- **A total's unit from the filters.** `Column(total=True, unit=Ref('company.currency'))`, or a callable that gets the
  report, works the unit out per run; the page answers `units`, the CSV header and money places follow it, and a run
  without a common unit shows no total for the column. The Playground's **Customer statement** totals in the chosen
  customer's currency ([docs/reports.md](docs/reports.md#a-unit-from-the-filters)).
- **Report drill down.** `Column(report='<report>', filters={'<its filter>': '<this column or filter>'})` links each
  cell to another report with filters from the row; reports keep reading their filters from the address. The link
  shows only to people who may run the target. **Sales by customer** opens the **Invoice register** for a customer
  ([docs/reports.md](docs/reports.md#drill-down)).
- **Remembered values.** `remember=True` on a field: a new record's form suggests the value the person last saved
  there, kept per person in `evlet_user_prefs`; `initial=` and `default=` apply when they have none
  (`GET /api/<model>/remembered`). The Playground's Payment remembers its currency
  ([docs/model-engine.md](docs/model-engine.md#remembered-values)).
- **CSV import.** `Meta.importable = True` (opt-in) adds Import to a model's list and `GET /api/<model>/import`,
  `POST /api/<model>/import/check` (a dry run that writes nothing) and `POST /api/<model>/import`: map columns to
  fields (`children.<table>.<field>` for Table rows, a key column groups rows into one record), check every record
  through the same create pipeline as the form, then create them all in one transaction or none, with an error CSV
  of the failing rows. Mappings can be saved per person. The Playground imports customers and expenses
  ([docs/model-engine.md](docs/model-engine.md#csv-import)).

## 0.4.21 (22-11-2026)

### Upgrading to 0.4.21

- **Use 0.4.21 instead of 0.4.20.** It is 0.4.20 with the install icons in the package; read the 0.4.20 notes
  below. No migrations, no renamed names.

### Fixed

- **The package carries the install icons.** The wheel and source distribution of 0.4.20 left out the desk's PNG
  icons (`evlet-icon-192.png`, `evlet-icon-512.png`, `evlet-icon-maskable-512.png` and
  `evlet-apple-touch-icon.png`), so an installed Evlet's manifest named icons it could not serve and browsers
  offered no Install. The package check now reads the per-instance manifest and fails when one of its icons is
  missing from the wheel or the source distribution.

## 0.4.20 (22-11-2026)

Tagged but not published; the package lacked the install icons. Use 0.4.21.

### Upgrading to 0.4.20

- **No migrations, no renamed names.** Apps keep working. A client that read derived or calculated values from an
  outcome's `new.values` reads `new.calculated`; `new.values` is now what to send back to create the record. A
  reverse proxy or gateway in front of the desk must let `/assets/evlet.webmanifest`, `/assets/evlet-sw.js`,
  `/assets/evlet-offline.html` and the `/assets/evlet-icon-*.png` and `evlet-apple-touch-icon.png` icons through
  without a sign-in, as it already does for the rest of `/assets`, and must not replace the pages'
  Content-Security-Policy with one that leaves out `worker-src 'self'` and `manifest-src 'self'`.

### Added

- **The desk is an installable web app.** Every instance serves a web app manifest at
  `/assets/evlet.webmanifest` with the application's name, the Evlet colours and 192, 512 and maskable 512 px
  icons (plus a 180 px `apple-touch-icon` for iOS), opening `/` in a standalone window. Each desk page (`/`,
  `/app`, sign-in, Docs, Settings) registers the `/assets/evlet-sw.js` service worker with scope `/`. It sends
  page navigations to the network and shows the fixed public notice `/assets/evlet-offline.html` only when the
  network fails; HTML, sessions, API responses, records and mutations are never cached, and it never touches
  `/api`. The worker's caches carry a fingerprint of the build, so each release is a new worker that deletes the
  caches of the one before once the old tabs close. When the browser offers installation, an "Install Evlet"
  banner appears above the page; its close button hides it on that device, and on iOS it is a one-line Add to
  Home Screen hint. The pages' Content-Security-Policy names `worker-src 'self'` and `manifest-src 'self'`. The
  Appearance preference **Offline notice and static assets** now only controls the static-asset cache
  ([docs/ui.md](docs/ui.md#installation-and-offline-notice)).

### Fixed

- **An outcome's new record can be posted back to create it.** 0.4.19 answered `Outcome(new=(model, values))` with
  the derived (`derived=True` fields and Tables) and calculated values in `new.values`, so a client that sent
  `new.values` straight back to `POST /api/<model>` or MCP `create_record` was refused with
  `DERIVED_FIELD_WRITE` (and the formulas with `COMPUTED_FIELD_WRITE`). `new.values` now holds only the fields
  and rows this user may write, as the record form would send them, and creates the record unchanged; the
  server works out the derived and calculated values again on save. The whole calculated record, as the form
  shows it, is in the new `new.calculated` key. Sending a derived or calculated value is still refused, whatever
  it is. Browser code that read derived values from `new.values` reads `new.calculated`
  ([docs/prompts.md](docs/prompts.md#outcome)).

## 0.4.19 (22-11-2026)

### Upgrading to 0.4.19

- **No migrations, no renamed names.** Apps keep working. A Link's `filters` may now be a list, and `Outcome(new=)`
  and Duplicate now answer calculated records; read the bullets below if your app relies on either.

### Added

- **Link filters: any of several groups, Table columns, and Refs through a Link.** `Link(filters=[{...}, {...}])`
  matches a record that fits any one dict (a single dict is one group and keeps working). `Ref("packs.unit")`
  reads a column of one of the form's Tables, unsaved rows included, compared with `__in`; `Ref("item.unit")` and
  `Ref("item.packs.unit")` read through a Link on the form, on the server, with the person's read permissions.
  `id` may be filtered. The picker and every save and move use the same groups. For "the item's own units":
  `Link(Unit, filters=[{"id": Ref("unit")}, {"id__in": Ref("packs.unit")}])` on the item and
  `Link(Unit, filters=[{"id": Ref("item.unit")}, {"id__in": Ref("item.packs.unit")}])` on a line
  ([docs/model-engine.md](docs/model-engine.md#any-of-several-groups-table-columns-and-refs-through-a-link)).
  For code that reads the schema: `behavior[field].filters` is a list when the Link declares a list.

### Changed

- **A new record that starts from other values arrives calculated.** An action's `Outcome(new=(model, values))`
  now answers the new record as `/api/_draft/<model>` works it out for the signed-in user: fetched fields read from
  the linked record as it is now, `derive()` and the formulas, with the outcome's values kept and only fields the
  user may read. (Correction: 0.4.19 also put the derived and calculated values in `new.values`, so posting them
  back to create was refused with `DERIVED_FIELD_WRITE`; 0.4.20 moves them to `new.calculated`, see above.) Enquiry → New quotation shows each line's unit steps, rate and amount at once, so a
  quantity typed next is no longer refused. More > Duplicate, and a new record the address fills in, send the copy
  to `/api/_draft` once as they open on a model with `derive()`; a blank new record sends nothing. Duplicate no
  longer copies fields fetched from a linked record (`initial=F("item.description")`): they are fetched again, so
  a copy shows the item's current description, unit and price
  ([docs/prompts.md](docs/prompts.md#outcome), [docs/ui.md](docs/ui.md#duplicate)). The answer of an outcome's
  `new` now also lists the fields the calculation filled; empty fields are left out.
- **List and sidebar: search on the tab row, card corners and the switcher icon.** With list tabs, the search box
  ends the tab row, after More, 240 px wide; on phones it comes first, on its own line above the tabs. The list card,
  the title row's primary New button and the Workspace switcher have 6 px corners (`--r-card`) and a light shadow
  (`--shadow-sm`); the sidebar's active item has the same corners and its border, with no shadow. The switcher shows
  the current workspace's icon on a 20 px tile in its colour ([docs/ui.md](docs/ui.md)).

## 0.4.18 (21-11-2026)

### Upgrading to 0.4.18

- **No migrations.** Apps keep working; three names are renamed with deprecated aliases (below), and a few
  behaviours are stricter. Read the bullets that apply to you.
- **Three names renamed; the old names still work and warn.** `evlet.App` is now `evlet.DevApp`, `State.Rule` is
  now `State.Move` and `evlet.Reference` is now `evlet.AnyLink`. Each old name returns the same class with a
  `DeprecationWarning` once per process, so `isinstance` checks and existing migrations keep working; nothing is
  stored differently. Switch to the new names before 0.5 (run your tests with `-W error::DeprecationWarning`).
  `makemigration` and the Controls export now write `AnyLink(...)`. `State(rules=...)` keeps its keyword
  ([docs/api-stability.md](docs/api-stability.md#renamed-in-04x-old-names-deprecated)).
- **Public API is otherwise additive.** `Session.count(..., cap=None)` counts at most `cap` rows; `evlet.testing`
  (`TestApp`, `Client`, `TestResponse`) is new for app tests; `/api/schema` carries `timezone`;
  `TenantApplication(jobs=None)` and `render_deployment(separate_worker=False)` are new keywords.
- **`evlet serve` no longer accepts first-admin setup over HTTP.** Create the Administrator with
  `evlet users set-password INSTANCE admin`; `evlet dev` and the Playground still print a sign-in link.
- **Everyone signs in once more on an instance with a domain.** Its session cookie is now `__Host-evlet_session`.
  Local instances keep `evlet_session`.
- **Regenerate deployment files.** Generated Caddy and nginx sites now send
  `Strict-Transport-Security: max-age=31536000`; once a browser has seen it, it refuses plain HTTP to that host for a
  year, so turn HTTPS off only after removing it and waiting. The generated systemd unit is sandboxed
  (`NoNewPrivileges`, `PrivateTmp`, `ProtectSystem=full`, `ProtectHome=read-only`, `ReadWritePaths` on the instance
  directory, which must exist before the unit starts) and reads an optional `EnvironmentFile=`. Re-run
  `evlet setup --host` or `evlet proxy`; the next `--apply` replaces the unit and restarts the service, and installs
  the rendered text itself (`deploy/` is for review only). `--service-user` / `EVLET_SERVICE_USER` picks the account.
- **Tenant deployments run jobs in the API process.** The generated layout is one process
  (`EVLET_TENANT_JOBS=1`); `--separate-worker` keeps the old API plus worker units.
- **Report runs stop after `EVLET_REPORT_SECONDS` (300)** with a 504; set `0` to turn the limit off.
- **Decimal and Currency text input is strict:** `1_000`, `+5`, `.5`, `5.`, exponents (including
  `str(Decimal('1E+2'))`), non-ASCII digits and surrounding spaces are refused, as `calc` already did. `Decimal`
  values from Python are unaffected.
- **Attachment names with control or format characters** (bidi overrides, zero-width characters) are refused.
- **Sign-in limits changed.** A sign-in that finishes gives its network attempt back, so the network limit (100 per
  15 minutes) counts failures. After 50 failures on one account from every network, networks it has not signed in
  from in 30 days get one attempt every 10 seconds between them
  ([docs/production-operations.md](docs/production-operations.md#sign-in-limits-and-password-hashing)).
  `EVLET_PASSWORD_SLOTS` (1 to 8) sets concurrent password hashes; a sign-in waits up to 3 seconds for one, behind a
  line that always leaves one HTTP write thread free. HTTP lane defaults scale with the CPU count and
  `EVLET_HTTP_QUEUE` bounds their queues.
- **The page config's `version` is empty before sign-in.**
- **`evlet dev --watch` is a no-op** that prints a notice; `evlet dev` reloads on its own.
- **The workspaces entry of `/api/schema` has new keys**: `home` on each workspace; `color`, `section` and `link` on
  each group; `icon` on each item, `badge` on model items and `new_tab` on URL items. A client that reads the older
  shape keeps working.
- **`home` is reserved.** A model stored as `home`, or a workspace, section, group or item labelled or keyed
  "home", is refused when the app is built. Rename it.
- **The Workspace switcher moved from the top bar to the top of the sidebar**, and parents no longer show how many
  shortcuts they hold while closed. Nothing to change in apps.

### Added

- **Section titles, coloured parents and Home in the sidebar.** `NavSection('Build', items=...)` is a bold title in
  capitals that never collapses. `NavGroup(..., color='teal')` draws the parent's icon on a tile in that colour,
  and its children's icons take it. A `Shortcut` placed directly in a section is a parent that is a link, with
  its own `icon=` and `color=`. `Workspace(home=True)` puts Home directly under the switcher, above every section
  ([docs/ui.md](docs/ui.md#workspaces)).
- **Child icons, new-tab links and badges.** `Shortcut(icon=...)` replaces the kind's icon. `Shortcut(url=...,
  new_tab=True)` opens an app path in a new tab; http(s) addresses do so by default. Both end with the
  open-externally icon. `Shortcut('task', badge={...})` shows a count beside a child. The count is bounded: it reads
  at most the newest 1,000 rows, applies the role's row scope and filters, and stops at 100 ("99+"), from
  `GET /api/_nav/badges` ([docs/ui.md](docs/ui.md#badges)).
- **`evlet.testing`** for app tests on real SQLite: `TestApp`, `Client` and `TestResponse`; `evlet app` scaffolds
  ship tests ([docs/testing.md](docs/testing.md)).
- **`docs/app-layout.md`**, a guide to the flat app layout `evlet app` creates; Getting started and Customizing use it.
- **`evlet backup --with-files`**; `evlet serve` accepts TLS files and warns on non-loopback plain HTTP.
- **`EVLET_IMAGE_ORIGINS`** narrows the desk's image sources in its Content-Security-Policy.
- **Every instance command accepts `NAME` or `--instance NAME`**, and `evlet --help` groups the commands.

### Changed

- **List tabs are pills with a dot in each state's colour.** Each tab shows a dot in its State step's or Select
  choice's colour, its label and a count chip. The open tab is on a light accent fill. Tabs that don't fit the
  card's width go in a **More N** menu at the end of the row ([docs/ui.md](docs/ui.md#list-tabs)).
  `Tabs({ pills: true })` and `TabItem.tint` draw them on screens of your own
  ([docs/ui-framework.md](docs/ui-framework.md)).
- **The sidebar is a light grey**, its active child a white card with a border, marked on the children's guide line
  in the parent's colour. Hover is a light grey. A parent whose one child has its own name is a single row.
- **Phones:** lists show cards and records one column under 640 px, and a list's search row comes first.
- **Faster cold load:** a browser that was signed in fetches the schema and settings with the session, behind the
  shell's outline instead of a blank splash.
- **Docs shows end-user Help** (the workspace's lists, Working with records, Keyboard shortcuts) to people who cannot
  open Controls; administrators and development servers still see the developer guide first.
- **Reads take no write turn.** Reports, exports, previews and prints read in one read-only snapshot; link-picker
  search runs bounded queries; event streams share one poller per app; route results are encoded off the event loop.
- **Toasts, forms and dates:** error toasts use an error tone and alert role and pause on hover; required fields are
  checked before create; the date picker follows the person's week start and date format; `today()` follows the
  instance time zone; a Skip to content link.
- **Clearer messages:** `evlet dev` serves an error page instead of hanging and lets `migrate` run beside it; Meta,
  reserved-name and import errors name the model and file; write refusals name the fields without revealing hidden
  ones; the 403 for a missing request header names it.
- **`evlet/cli/main.py` is split** into per-command modules; every help text, error and exit code is unchanged.

### Fixed

- **A `DropIndex` by an index's first names after its field was renamed and the name reused.** 0.4.17 renamed the
  field in `Meta.indexes` entries, so after `RenameField("party", "kind", "role_kind")` and a new `AddField` named
  `kind`, a later `DropIndex("party", ("kind", "record_id"), unique=True)` resolved `kind` to the new field, left
  the renamed entry and its database index in place, and an instance created before the rename stopped with
  "party: Meta.indexes differ". The `DropIndex` now matches the index by the names it had when it was made when no
  index has the names given, and drops the database index on the columns they have now. Instances already past the
  `DropIndex` are not affected ([docs/model-engine.md](docs/model-engine.md)).
- **Links from other sites open the page.** A link to an Evlet page from an email, a chat, a search
  result or another website answered 403 `Cross-site request rejected`. A top-level page load
  (`GET`/`HEAD`, `Sec-Fetch-Mode: navigate`, `Sec-Fetch-Dest: document`) of a browser page now gets
  the page, and the visitor signs in there if their session cookie didn't come with the link. `/api/`,
  frames, fetches and every write stay rejected cross-site
  ([docs/business-capabilities.md](docs/business-capabilities.md)).
- **A new app on an instance that already has apps** gets its tables from its models.
- **Print** shows DateTime values in the instance time zone; raw-session Sequences date by the session time zone;
  job retry backoff counts from the failure; dates in years 0001 to 0099 round-trip.
- **Security hardening:** image uploads and profile photos refuse decompression bombs by their header dimensions;
  print templates have size and time budgets and at most two renders at once; the mailbox OAuth code stays out of
  access logs. When Eva's MCP client table is full (1,000), a new registration replaces the oldest one that is at
  least 10 minutes old and never connected, so registrations cannot keep the table full; Deny redirects only to
  known clients.

## 0.4.17 (20-11-2026)

### Upgrading to 0.4.17

- **Nothing to change.** No migrations and no public API removed; every addition is a new keyword argument
  (`Table(append_when_released=...)`, `Decimal(display_scale=...)`) or a filter key that was refused before.
- **Turning `append_when_released` on for a table that already holds rows on released documents** takes that table
  out of their released content, so the release hash no longer matches: the next write keeps the release's snapshot
  marked drifted (with a warning in the log) and the next release takes a new number. A new table declared with the
  option, as finance_v1's arrivals would be, does not change any hash.
- **The frontend accepts Node 22.22.2+ as well as 24.15+.** Nothing to change on Node 24.

### Added

- **Link filters on the linked record's own fields, with an operator.** A Link's `filters=` key may name an operator
  of the list route: `Link(Location, filters={"kind__ne": "transit"})`, `{"direction__in": ["out", "both"]}`. The
  picker leaves those records out, and the server refuses one on every save and every move with a field error.
  Before, a filter only compared for equality, so an app needed a derived flag on the target and a check when the
  document posted ([docs/business-capabilities.md](docs/business-capabilities.md#link-filters)).
- **A table code can append to on a released document.** `Table(Arrival, append_when_released=True)` is a log of
  what follows the release: trusted code (an action, a hook, a job, `context`) may add rows at its end while the
  record is locked, the saved rows stay as they are, and no request may add one. Its rows are not released content.
  finance_v1 showed a Stock Transfer's arrivals as a separate model in a Related block instead
  ([docs/states-actions.md](docs/states-actions.md)).
- **A Related block lists up to 12 fields** as columns, instead of 6 ([docs/ui.md](docs/ui.md)).
- **Display precision for a Decimal.** `Decimal(scale=6, display_scale=2)` shows at most two places without trailing
  zeros (`0.000000` as `0`, `1.500000` as `1.5`) on forms, grids and lists; storage, validation, calculations and
  migrations are unchanged ([docs/model-engine.md](docs/model-engine.md)).
- **A remark on a system move.** `context.move(Model, id, key, remark=...)` on a rule with `by=()` was refused with
  "takes no remark" unless the rule declared one. Code may give any system move a remark now, and the Activity's
  `moved` entry keeps it like a person's; `remark="required"` refuses the move without one
  ([docs/states-actions.md](docs/states-actions.md#system-moves)).

### Fixed

- **`/app` opens the start page.** GET `/app` (the desk's base with no screen) answered 404; it redirects to `/` now,
  where a signed-in person lands on their start page, the first list their role can open
  ([docs/routing.md](docs/routing.md)).
- **The frontend installs and builds on the Node 22 LTS.** `frontend/package.json` asked for Node 24.15+ and `.npmrc`
  enforces it, so `npm ci` refused Node 22. The range is `^22.22.2 || ^24.15.0` now (22.22.2 is the lowest version
  jsdom, the test environment, accepts); CI installs, tests and builds on Node 22.22.2 as well, and a frontend test
  checks that every locked package admits both floors ([CONTRIBUTING.md](CONTRIBUTING.md#install-for-development)).
- **A `DropIndex` after a `RenameField` drops the database index.** After a rename the index stayed on the renamed
  column, so a `DropIndex` naming the old fields cleared Evlet's schema but left the index in the database, and an
  instance could not migrate past the rename while a `Meta.indexes` entry named the field ("Meta.indexes differ").
  A `RenameField` now renames the field in the entries that cover it, and a `DropIndex` by the old or the new names
  drops the index on the columns they have now. finance_v1's 0009 data step that drops the index by name is no
  longer needed ([docs/model-engine.md](docs/model-engine.md)).
- **A zero reads as a value in a collapsed section's summary.** A stored 0.00 (a paid invoice's `outstanding`), a zero
  quantity at its default and No showed as "Not set" on the closed "More information" row. Only an empty value (null or
  '') does now; the row's "3 of 5 filled" count is unchanged.
- **A schema change of an append-only (ledger) table migrates without `SetAppendOnly` around it.** An `AlterField`
  (finance_v1 gave `posting.kind` a new Select choice), a `RenameField` or a `RetireField` failed unless the migration
  turned append only off and on again, which `makemigration` does not write. `migrate` now lifts the append-only
  triggers around each such operation inside the migration's transaction and adds them back at once, so a `RunData`
  step after it still cannot update or delete rows. `DropField` and `AlterField(fill=...)` stay refused
  ([docs/ledger.md](docs/ledger.md)).
- **An MCP client is asked for approval once for an action that opens a prompt.** `run_action` on an action whose
  body only returns a Prompt (finance_v1's Confirm, Deliver, Invoice, Return goods) or that declares `inputs=` asked
  for approval, and submitting the prompt asked again. Opening it is a read now; the approval is asked on the
  `answer_prompt` call that writes ([docs/tools.md](docs/tools.md)).

## 0.4.16 (20-11-2026)

### Upgrading to 0.4.16

- **Nothing to change.** No migrations and no public API removed. A `DropIndex` of an index an instance
  already lacks, which one of its earlier applied migrations made, now passes and leaves that instance's
  schema and database unchanged.

### Fixed

- **`DropIndex` migrates an instance that never had the index.** An instance created from models that no
  longer declared an index records the migration that made it, but not the index. A later `DropIndex` of
  it now leaves that instance unchanged instead of stopping with `there is no unique index ... to drop`;
  an instance that has the index drops it as before. A `DropIndex` of an index no applied migration made
  (an `AddIndex`, or a `CreateModel`/`AddTable` model that declared it) is still refused. No app change.
- **Discovery skips `Child` classes in `models/`.** A module-level row model, such as a shared line base or a
  line two documents' `Table(...)`s use, is no longer collected as a top-level model (which `Registry`
  refused with `... is a Child row model`). `Meta.abstract` on such a base is no longer needed.
- **Docs.** `@validate` has no `context.session`, so a check moved back from the ledger reads stored values.

## 0.4.15 (20-11-2026)

### Upgrading to 0.4.15

- **No migrations and no public API removed.** `RunData` gains `seed=False` and `evlet` exports `DropIndex`.
- **Seed steps run on new instances.** `RunData(..., seed=True)` now also runs on a new database and on a
  baseline database, at startup and through `migrate()`, after the tables are created, against the current
  models. Mark the data steps that create starting records `seed=True` (in a new migration: changing an applied
  one changes its checksum), keep them working with today's models and make them idempotent. Other data
  steps still do not run on a new database.
- **The migration plan writes `DropIndex`.** `evlet migrate --plan` and `database.plan()` now suggest
  `DropIndex` for an index the models no longer declare, written before any `AddIndex`, instead of leaving a
  `Meta.indexes differ` mismatch. `DropField` now takes the `Meta.indexes` entries that name the dropped field
  out of the plan as well.
- **`derive()` sees suggestions.** An `initial=` suggestion that reads nothing `derive()` sets now fills its field
  before `derive()` runs, on a document created from Python, the API or a prompt (only the browser did before).
  `derive()` code that treated such a field as empty on those paths now reads the suggested value.
- **A field whose `applies_when` or `initial` waits on `derive()` is readable in `derive()`.** It reads the
  caller's value, and the rule applies after it. Only formulas (`compute=`) over a derived value still raise
  `derive() read ..., which depends on ... that derive() sets`; `Registry.derive_split()` now maps only those.
- **`@validate` runs once per save, before `@release`.** A move into the released set no longer runs `@validate`
  (and `Extend` checks) a second time after `@release`; calculations and field checks (required, locks, Links,
  `min_rows`) still run again. A check that relied on seeing what `@release` posted must move into `@release`.
- **Values code sets on a new draft are caller values.** An attribute set on a prompt or a new document's draft,
  a value set in a prompt's `load()`, starting values (`Prompt(field=...)`) and the rows code assigns to a Table
  are no longer replaced by `initial=` on `submit()` or save. Code that relied on the suggestion winning should
  stop setting the field.
- **A `Record` reads its virtual values.** `context.get(...)` and `context.list(...)` records (and their Table rows)
  now give `stored=False` fields their calculated value, computed on the first read of one, instead of `None`.
  Tests that called `business.virtual_values` to read them can read the attribute. A row read through a record
  now gives `None`, not `AttributeError`, for a declared field the detail left out.
- **Model scripts are served from the app package.** A script's address is now
  `/assets/scripts/<hash>/<path in the app>` (`purchase/purchase_order.js`), and the hash covers every `.js` file
  of the app. `Meta.script` may use `..` inside the app; a path out of it fails at start-up with "leaves the app
  package" instead of "name a .js file". Tests that pinned a script URL or matched the old message need updating.
  Copies of a shared script kept beside each model can go: import it by relative path (`../trade.js`).
- **`Meta.abstract` is a Meta option.** A base class that declares it gets no table; a model inheriting such a
  base's `Meta` stays concrete. Registering, linking to or resolving an abstract class fails naming it.
- **`Outcome(new=..., open=...)` accept a model name.** A name is resolved, and its values serialized, when the
  outcome is answered; `Outcome` gains `resolve(registry)`, and `documents.add_outcome` takes the registry.
- **A Table column its rule hides on every row is not shown.** In the grid (editable or locked), a field whose
  `applies_when` or `visible_when` is false on every row has no column until a row shows it. A frontend test that
  counted columns under such a rule needs updating.

### Added

- **`DropIndex(table, field, unique=False)`**, the counterpart of `AddIndex`: a field name clears the field's
  `index` (or, with `unique=True`, `unique`) flag, a tuple removes the `Meta.indexes` entry. It drops the
  database index with those columns and that uniqueness. A changed index migrates as a `DropIndex` and an
  `AddIndex` ([docs/model-engine.md](docs/model-engine.md#explicit-migrations)).
- **Seed data steps.** `RunData(function, seed=True)` creates starting records on every instance, new ones
  included ([docs/app-upgrades.md](docs/app-upgrades.md#seed-data-on-new-instances)).
- **Abstract models.** `Meta.abstract = True` declares a shared base with fields, Tables and `derive()` that
  has no table, schema entry or migration of its own ([docs/model-engine.md](docs/model-engine.md#abstract-models)).
- **One script root per app.** A model, prompt or `Extend` script may import any `.js` file of its app
  across folders ([docs/model-scripts.md](docs/model-scripts.md#the-script-file)).
- **`record.model`**, the model class of a bound record, as on a draft ([docs/prompts.md](docs/prompts.md)).
- **Model names in `Outcome`:** `Outcome(new=("deliveryorder", values))` and `Outcome(open=("invoice", id))`.

### Changed

- `initial=` suggestions that read nothing `derive()` sets now fill before `derive()` on every path, and values
  code sets on a new draft or prompt are no longer replaced by them.
- `@validate` and `Extend` checks run once per save, before `@release`.
- Model scripts are served from the app package at `/assets/scripts/<hash>/<path in the app>`.
- `documents.add_outcome` takes the registry, and `Outcome` resolves model names when answered.
- The migration plan writes `DropIndex` for an index the models no longer declare.

### Fixed

- `initial=` suggestions ran after `derive()` outside the browser
  ([docs/model-engine.md](docs/model-engine.md#derived-values)).
- A rule over a derived field made the field unreadable in `derive()`.
- A payment check that read the invoice's outstanding refused every payment, since `@validate` ran again after
  `@release` posted ([docs/states-actions.md](docs/states-actions.md)).
- `initial=` overwrote values set on a new prompt or draft by code, `load()` or starting values
  ([docs/prompts.md](docs/prompts.md)).
- A `Record` from `context.get`/`context.list` read virtual fields as `None`, while one refreshed after a write had them.
- A grid column stayed, empty, while its field's rule hid the field on every row (a Rate under standard pricing).

## 0.4.14 (19-11-2026)

### Upgrading to 0.4.14

- **No migrations and no public API removed.** Apps on 0.4.13 run as they are; the new options change nothing
  until an app uses them. (The Playground adds its own migration `0022_expenses` for its Expense example.)
- **`initial=` suggestions no longer overwrite what the caller set.** A suggestion now refills only after a write
  that changes one of its inputs, never over a value sent in the same write, and no longer on a save that changed
  something else. An app or test that relied on a suggestion re-firing on any save, or replacing a value sent on
  create, must now set that value itself or make the field a `compute=`.
- **Rule states carry `visible`.** `Document.rule_states()` / `ruleStates()` and a field's `rules` cell now hold
  `{applies, required, locked, visible}`. Tests that compare a rule state dict exactly, or frontend code that sets
  a field's `rules` cell itself, add `visible` (true unless `visible_when` is false).
- **New refusals, only for the new options:** `visible_when` with `required=True`, `required_when`, `hidden=True`
  or `visible_if`; `Table(applies_when=...)` with `required`/`min_rows` or `derived=True`; `Table(visible_when=...)`
  with `required`/`min_rows`; `Table(totals=...)` naming an unknown, hidden or Table name, or a field twice.
- **Derived-value preview has no pause.** `PREVIEW_PAUSE_MS` is gone from `model/record.ts`. A frontend test that
  advanced fake timers by 600 ms to wait for `POST /api/_draft` should await the request instead.
- **A hook on a Prompt** (`on_change=`, `Js(...)`, `look=Js`, `control=`) now asks for `Meta.script` by name
  instead of being refused outright; a test matching the old message needs the new one.
- **Record page changes visible to UI tests:** Related is a section of count chips, its rows loaded only when it
  opens (`GET /api/{model}/{id}/related` counts first), and a Boolean on the record page is just its switch, with
  no Yes/No text or pencil. Frontend tests that clicked the old Related rows or read "Yes" from a Boolean value
  need updating.

### Added

- **Model scripts in prompts.** A Prompt takes `Meta.script` and `Meta.on_open`, and its fields and its Table rows'
  fields take `on_change=`, `tooltip=Js(...)`, `look=Js(...)` and `control=`, as on a model. A hook on a prompt
  without `Meta.script` now fails naming the field, instead of every hook being refused. The open response carries
  the script, the modal runs it over the prompt's form (`id` null, `is_new` true; `call`, `move`, `save` and
  `reload` reject), and closing the modal makes its views inert. Custom blocks stay unsupported in a prompt
  ([docs/model-scripts.md](docs/model-scripts.md#in-a-prompt)).
- **`visible_when=` on fields.** A finite Boolean such as `F("payment") == "card"` that hides the field
  while it is false, live in the browser. Display only: the value is kept, saved and validated as usual,
  so it is not a permission boundary. An undecided rule shows the field. A required field (`required=True`
  or `required_when`) cannot have it; use `applies_when` with `required_when` for that.
- **`applies_when=` and `visible_when=` on `Table(...)`.** `visible_when` hides the whole Table block.
  `applies_when` false hides it, calculations read it as empty, and a save removes its rows, as for a field
  that does not apply. Passing either to `Table` raised `TypeError: unexpected keyword argument` before.
  `Document.table_states` / `tableStates` report them; `rule_states` / `ruleStates` now include `visible`.
- **Declared totals under a table.** `Table(Line, totals=("net_total", "discount_percent", "grand_total"))`
  names fields of the owning model to show under the table, in that order, in place of the inferred totals:
  a read-only value for a calculated or locked field, the usual control for one people edit (the lines below
  recalculate as it is typed), no line while its `applies_when` or `visible_when` is false, no stack while the
  Table itself is hidden by its rule, the last line as the grand total. The
  fields count as placed, so they leave Details and Other; a layout block that names one is warned about. A role
  that cannot read the table sees them where the layout would otherwise put them. The
  schema's `children` entry carries `"totals"`. A Table without `totals=` is unchanged
  ([docs/ui.md](docs/ui.md#record-layouts)). The Playground's Quick invoice shows a discount stack.

### Changed

- **Related is a section of count chips.** After More information, each relation is a chip with a count badge; the
  counts come from one read, `GET /api/{model}/{id}/related` (row scope applied, only relations the role can see),
  sent when the section first scrolls into view, and rows load only when a relation's list shows. Number cards show
  a placeholder until their measures arrive after the record paints ([docs/ui.md](docs/ui.md)).
- **A Boolean on the record page is just its switch**, at rest and while editing: click, Space or Enter flips and
  saves it, with Undo; read only shows it disabled. Forms and table cell editors draw the same bare switch.
- **Derived values show without the 600 ms pause.** The form changes the draft only when an edit is committed, so
  the pause before `POST /api/_draft` guarded nothing and delayed every derived value. The preview now goes at once:
  changes in one turn of the event loop as one request, at most one in flight, and once more when it returns if the
  draft moved meanwhile; a stale answer is still dropped. `PREVIEW_PAUSE_MS` is gone (an internal name).
- Link dropdowns, record pickers and the search bar also search the model's own text fields the
  option shows with `F("field")`, so typing what the subtext says finds the record ("fifo" in
  `code · valuation`). Those matches rank after the title and `Meta.search_fields`.

### Fixed

- **A suggestion (`initial=`) no longer overwrites what the caller set.** One that reads a calculated field fired
  on any save (a rate typed under manual pricing was replaced when only a note changed) and over a value sent on
  create; one that reads through a Link that is itself suggested replaced a value sent in the same create. An
  input now counts as changed only when its value after the write differs from the saved one, and a value the
  caller sent always stays, in the browser and on the server (API, MCP, Eva, imports)
  ([docs/finite-calculations.md](docs/finite-calculations.md)).
- **Keys typed in a script control in a table cell reach it.** The grid started its own edit and swallowed the
  first key, so typing 25 gave 5. While the focus is inside a control drawn by `control=`, its keys are its own; the
  grid keeps Tab and Shift Tab ([docs/model-scripts.md](docs/model-scripts.md#control)).
- **A prompt's fields are readable on a phone.** Its field grid stayed four columns (68 px each at 390 px wide, a
  date showing one character), because the rules that narrow it belong to the record page. It now narrows with the
  dialog's own width, at the same steps.
- **A prompt Table that `load()` filled offers no Add row.** The modal still showed Add row, Enter on the last cell
  added a blank row and Duplicate copied one, and submit then refused it (422). The open response now gives such a
  table `max_rows` at its rows, and Duplicate and Insert below respect `max_rows` like Add row.

## 0.4.13 (17-11-2026)

### Upgrading to 0.4.13

- **Nothing to change.** No migrations and no public API removed; apps on 0.4.12 run as they are.
- **Deleting selected table rows now asks first** (by button, or by Enter while rows are selected). A
  frontend test that clicks Delete must confirm the dialog too.
- **Model scripts and extensions are opt-in**: `Meta.script` and `Extend` change nothing until an app uses them.

### Added

- **Model scripts.** `Meta.script = "quotation.js"` names one plain JavaScript file next to the model, and the
  model names which of its methods runs where: a field's `on_change=`, `tooltip=Js("method")`, `look=` (a fixed
  `"strong"`, `"muted"`, `"success"`, `"warning"` or `"danger"`, or `Js("method")`) and `control=` (the input,
  in forms and table cells), `Main(custom=)` and `Section("Title", custom=)` blocks, and `Meta.on_open`. The script
  extends `evlet.Model` and reaches the record only through a small API (`this.field`, `this.table`, `this.call`,
  `this.move`, `this.save`, `this.api`, `this.ui`). It loads from a hashed `/assets/scripts/` address when a record
  opens; the CSP is unchanged, no build step or Node is involved, and the server never depends on it. A missing
  file, a hook on a model without a script, or a script on a Table row fails at start-up
  ([docs/model-scripts.md](docs/model-scripts.md)). The Playground's Employee shows each hook.
- **Extend another app's model.** `class AcmeQuotation(Extend)` with `Meta.model = "quotation"`, registered with
  `AppDefinition(extensions=(...))` (a flat app's are found like its models), adds `@validate` checks that run
  after the model's own, `on_change` hooks on existing fields (`Meta.on_change = {"customer": "check_blacklist"}`)
  and its own script with `on_open`, in app install order. It cannot add or change fields, formulas, states,
  actions or the model's hooks; unknown names fail at start-up
  ([docs/model-scripts.md](docs/model-scripts.md#extending-a-model-from-another-app)).

### Changed

- **The README no longer asks for Node to build app TS/JS extensions**: there are none to build; app browser
  behaviour is a model script.
- Two-line options in a Link dropdown get room between their title and subtext.
- Search results in a Link dropdown and ⌘K mark the part the typed text matches with a light tint.
- Tab from the field before a child table goes straight to its first cell. The ↗ arrow on a Link
  field and the Focus and Columns buttons by a table's title take no Tab stop.
- As the window narrows (or zooms in), a record page's activity column folds first, at 1380 px, and
  the menu after it, at 1220 px. Folded, it is a named button ("Activity") at the end of the
  breadcrumb row instead of a bare edge arrow. `DocFrame(narrowWhen=...)` takes the media query.
- With rows selected, Enter in a child table deletes them. Deleting selected rows, by key or button,
  now asks first; Undo stays in the toast.

## 0.4.12 (17-11-2026)

### Upgrading to 0.4.12

- **`Meta.search_fields` is checked when the class is defined**: up to eight distinct names of the
  model's fields. A typo now fails at import instead of when the schema is built.
- **Search results change order** for models with `Meta.search_fields`: Link dropdowns, record pickers
  and the search bar now rank fuzzy matches instead of listing text matches in list order. To keep the
  old behaviour for a model, remove `Meta.search_fields` (its default search fields still serve the
  list's search box). The list's own search box is unchanged.
- **Custom `LinkSource`s** (`frontend/src/evlet/ui/fields.ts`): `search()` gets a fourth argument,
  the Link's context; `canCreate()` and `create()` are new and optional. Front ends that call
  `apiLinks(api, schema)` need nothing; pass `{ quickCreate }` to offer Create new.
- Apps that tested the Link dropdown or the palette against `GET /api/{model}?q=` should expect
  `GET /api/{model}/search` instead.

- **Braces in `help_text` now name fields.** A help text with a literal `{` or `}` fails when its class
  is defined; write `{{` and `}}`. A help text whose braces name a field that does not exist fails with
  the model, field and name.
- **To show a subtext under a Table cell,** name the row's fields in the field's existing `help_text`,
  such as `rate = Currency(..., help_text='per {uom}')`. No new attribute, migration or frontend change is
  needed; plain help text keeps showing only in the row editor and on forms.

### Search and Link options

- **Fuzzy, ranked record search.** A model with `Meta.search_fields` is searched in its title and those
  fields by Link dropdowns, record pickers and the search bar: whole value, then start, then a word's
  start, then inside a word, then the characters in order. A new route, `GET /api/{model}/search`,
  serves all three with the role's row scope and readable fields
  ([docs/model-engine.md](docs/model-engine.md#record-search-and-link-options)). Limits are in
  [docs/performance.md](docs/performance.md#record-search).
- **Link filters on the server.** The dropdown sends the Link's name and only the form values its
  `Ref` filters read; the server applies the filters as declared.
- **`Option`** (`from evlet import Option`): what a Link option shows, title and a muted subtext below
  it, declared as text, `F("field")`, `F("link.field")` and `Count`, `Sum`, `Min` or `Max` over a related
  model, keyed by form values with `Ref`. Set it on `Link(..., option=)` or the target's `Meta.option`;
  `hook=` runs trusted code for the rest.
- **Create new from a Link.** The dropdown's last option, for people who may create the target, opens a
  quick form with the typed text in its title and the filter values filled in; the Link selects the new
  record.
- The Playground shows each: customers by name or email with the email below, invoice options with their
  customer and total, and projects with what was invoiced to the invoice's customer.

### Fixed

- **Mod+S (⌘S or Ctrl+S) while a child table cell or the record's title is being edited** commits
  that value first, as leaving it would, so the save includes it and the cell shows it. Text that
  can't be read still stops the save with the field's error, as in a parent field.
- **A child table's Link cell shows its ↗ go-to arrow on hover** while the table is not being
  edited, as a Link field does: nudged, with the "Open <name>" hint. It stays out of the Tab order.
- **Tab into a child table takes one stop.** Tab from the field before it starts editing its first
  editable cell (Shift+Tab from after it, its last), or lands on Add row when it has no rows. Row
  selection and the column controls are reached from the cells with ← and ↑
  ([docs/ui.md](docs/ui.md#field-and-tab-order)).

### Added

- **The record's side column (activity and attachments) folds to its edge** from a round button
  like the sidebar's collapse button, and the choice is remembered per user.

- **Reactive help text and Table row subtext.** `help_text` may name fields in braces: `{uom}` on the
  same record or row, `{parent.currency}` on the record that owns a Table row. The browser fills them in as
  the values change, with no request; a choice reads by its label and a Link by its record's title. In a
  child table such a help text shows as a small grey line under the cell's value (`help_text='per {uom}'`
  reads "per Box"), and the row keeps its height; plain help text stays in the row editor. Names are
  checked when the class is defined, and the schema lists them in `help_fields`
  ([docs/model-engine.md](docs/model-engine.md#reactive-help-text)). The Playground's Quick invoice now
  has lines with item, unit, quantity and rate.

## 0.4.11 (17-11-2026)

### Upgrading to 0.4.11

- **`@release` runs on every move into the released set** (the steps declared `release=True`), and
  `@release.exit` on every move out of it, whether or not the content changed: they are the posting
  hooks, like `on_submit` and `on_cancel`. A new version number is still recorded only when the
  versioned content changed; an unchanged re-entry gets the same number again. Moves within the set
  run neither hook ([docs/states-actions.md](docs/states-actions.md#releases-and-versions)).
- **Declare `@release.exit` with `@release`.** A model with `@release` and no `@release.exit` fails
  when the class is created, unless no rule leaves the released set.
- **Versioned content does not change inside the released set.** A move within the set, an action
  or a hook there that changes a versioned field is refused with 409 (`due_date is part of the
  issued document; reopen it to change it`). Mark process fields `versioned=False`, or reopen first.
- **`release=True` and `final=True` imply `lock=True`.** `lock=False` with them fails at
  declaration; `lock=True` may stay.
- **The manual Release is removed:** `POST /api/{model}/{id}/release`, `Context.release()` and the
  `release` permission operation (drop it from `Rule(...)` operations; `restore` stays). Versions come
  only from moves by rules. There is no compatibility path, by owner decision.
- **`Effect`, `Swap`, `Negate` and `Meta.effects` are removed**, with the `evlet effects check`
  command, the record page's Postings row, `_effects` in details, `effects` in the schema and new
  `effects` Activity entries (old ones stay, without their targets). Post in `@release` through
  `self.context.session` and reverse in `@release.exit`
  ([docs/states-actions.md](docs/states-actions.md#hooks)). Former effect targets are ordinary models:
  make them read only with `Meta.api = "read"` (or `Meta.ledger = True`) and declare
  `source = Reference(index=True)` where you look rows up by source. A posting row dated in a closed
  period is refused by that row's own period, keyed by its period field; reversals are no longer
  re-dated to the first open day. Rows effects wrote stay as ordinary data; there is no framework
  migration. `Meta.effects` fails with a message pointing to the hooks.
- **Protections follow the released set, not effect rows.** A record in a `release=True` step keeps
  its saved results for every writer, refuses `"_calculation": {"recalculate": true}` (409 `This
  record is released, ...`), and `Recompute` skips it unless `--recompute-posted`. Records that left
  the set (voided ones too) are recalculated.
- **Declare derived values on the field; `Meta.derives` is removed.** Mark each field or Table that
  `derive()` sets with `derived=True`: `line_count = Integer(derived=True)`, `tax_lines =
  Table(TaxLine, derived=True)`, and `rate_aed = Decimal(scale=6, derived=True)` on a `Child` row for
  what was `"lines.rate_aed"`. Then delete `derives` from `Meta`; a model that keeps it fails when
  defined (`Meta supports ...`). The same checks apply, now on the field
  ([docs/model-engine.md](docs/model-engine.md#derived-values)).
- **`derive()` may no longer read a formula that depends on what it sets.** Doing so raises
  `AttributeError` (`derive() read total, which depends on tax_lines that derive() sets`); before, it
  read the previous value. Compute that value in `derive()` instead.

### Changed

- **`derive()` sees formula results.** Formulas that read nothing `derive()` sets now run before it,
  and those that read a derived value after it, on both the finite-v1 and legacy formula paths. A VAT
  summary built in `derive()` from `line.amount` (`qty * rate`) now sees this write's amounts on a new
  or edited line, and `tax_total` / `total` formulas read the summary
  ([docs/model-engine.md](docs/model-engine.md#derived-values)).

- **`Prompt` replaces `Slip` and `Dialog`** ([docs/prompts.md](docs/prompts.md)). An action is the button, a
  Prompt the form it opens, its `submit()` the callback. Removed, with no compatibility path (owner decision):
  `Slip`, `present()`, `Application(slips=...)`, `/api/_slips/*`, slip `source`, `menu`, `roles`, `permission`,
  `becomes`, `review`, `hand_in`, `hand_in_label` and tuple `layout`, slip buttons and `slips` in the schema,
  `?slip=` record links; `Dialog`, `/api/_dialogs/*` and `dialog: true` actions; `evlet_operations` (framework
  step `0017_prompt_tickets` drops it and adds `evlet_prompt_tickets`). To upgrade a slip with a source or a
  dialog: declare `class X(Prompt)` with `Meta.title`, `Meta.primary` and `Meta.layout` (`Main`, `Section`),
  move `hand_in(self)` / `submit(self, source)` to `submit(self)` (the source is `self.source`), and add an
  `@action` on the source model that returns it. A menu slip becomes an `@api` function that returns the prompt,
  shown by `Shortcut(api='app.name', label=...)` (`Shortcut(slip=...)` is removed). `becomes` with `review`
  becomes `return Outcome(new=(Model, values))`; without review, create the record in `submit()`.
  `Outcome(present=...)` is removed: return the next Prompt.
- **Actions answer their outcome under `_outcome`**: an `Outcome` as `{message, open, new, data}`, a prompt as
  `{"prompt": {...}}` with a single-use ticket for `POST /api/_prompts/{ticket}/check` and `/submit`. An action
  that returns a prompt writes nothing.
- **`context.get`, `context.create` and `context.list` rows are bound records**, not `Snapshot`s or dicts:
  values as attributes (Python values), actions and state rules as methods, `save()`, `delete()`, `move()`,
  `reload()`, and `record['field']` / `record.get('field')` for the JSON value. `context.create(...)['id']`
  still works. A model whose field, action or rule key shares a name with another, or with `save`, `delete`,
  `move`, `reload` or `get`, fails when the class is created: rename one.
- **Trusted Python writes read-only fields** through `context.update` and bound records (HTTP callers still
  cannot), and calling an `@action` on a record built by hand raises `Get the record through a context`.
- **Action inputs open as a prompt.** Over HTTP an action with `inputs={...}` sent without them answers
  `_outcome.prompt`, an anonymous prompt whose submit runs the action; sent with them it runs as before. The
  browser's action and move dialogs (`ActionDialog`) are the prompt modal now.
- **Prompts and report filters run finite expressions.** The refusal of `F(...)` on transient forms is gone.
- **`Action(...)` is removed**, with `Application(actions=...)`, `AppDefinition(actions=...)` (and
  its `actions(services)` factory) and the legacy `POST /api/{model}/{id}/actions/{name}` route for
  registered handlers. Declare actions as `@action` methods on the model: change the record through
  `self`, write other rows through `self.context.session`, queue jobs with `self.context.enqueue(...)`
  ([docs/business-capabilities.md](docs/business-capabilities.md#model-actions)). A model with an
  `@action` is a document, so its writes go through the document pipeline (updates need `If-Match`).
  New app scaffolds no longer have `actions/__init__.py`. There is no compatibility path, by owner
  decision.

### Fixed

- **No `/api/_eva` 404 on every page load.** `GET /api/_settings/me` now carries `eva`: true exactly
  when Eva's routes answer the person (the same check as `/api/_eva`). The browser asks for Eva's
  status only then, so a workspace without Eva configured, or a person without Allow Eva, makes no
  failing request and logs no console error. Backend checks are unchanged ([docs/eva.md](docs/eva.md#evas-routes)).
- **Getting started describes the development sign-in as it is.** The first `evlet dev` link leads to
  "Set your password" and then two-step set-up when admins need it; later links sign straight in
  ([docs/getting-started.md](docs/getting-started.md), [docs/cli.md](docs/cli.md#development-sign-in-links)).
- **`evlet upgrade` works when Evlet is installed from source.** With an editable or other source
  install in the project's `.venv` (from pip's `direct_url.json`), it skips the package step, says the
  framework is installed from source and where, and asks you to update that code with git. It still
  stops any served instance, backs up, migrates and restarts. `--to` is refused there
  ([docs/cli.md](docs/cli.md#upgrade-evlet-on-a-server), [docs/app-upgrades.md](docs/app-upgrades.md)).

## 0.4.10 (15-11-2026)

### Upgrading to 0.4.10

- **Name every State field `docstate`.** A State under any other name now fails when the class is
  defined, for example `Invoice.status is a State: name the State field docstate (rename it with a
  migration; docs/states-actions.md)`. Rename the field in the model (`docstate = State(...)`) and add
  an app migration that moves its column and values:
  `Migration("0007_docstate", RenameField("invoice", "status", "docstate"))`. Then update everything
  that read the old name: `Meta.board`, `Meta.status` (when it named the State), `Meta.list_tabs`,
  `Meta.list_fields`, `Meta.layout` and `key_fields`, every `F("status")` in rules, guards,
  `available_when` and measures, `self.status` in hooks and actions, filters such as
  `{"status": "issued"}`, `read_fields`/`write_fields`, and HTTP clients that read or filter
  `status` on these models. There is no alias and no deprecation release, by owner decision. Activity
  entries written before the rename keep the old name, as they were hashed.
- **Stored settings.** The migration's `RenameField` also renames the field in the Controls settings
  stored for that model: its field override (label, help text, hidden), list views (columns, sort
  and tabs), layouts and side panels, roles' readable and writable fields, and the filters of
  workspace shortcuts to the model. Redo by hand, in Controls, the settings that name it inside text:
  naming series formats and conditions, Approval Rules overrides, custom field rules and print
  designs (`doc.status`). Controls lists any that no longer check under Needs attention. Column
  choices a browser kept for a list may reset once.

- **Frozen migration classes.** A migration file that freezes a model class declaring a State under
  another name (`CreateModel(Frozen)` with `status = State(...)`) no longer imports, and renaming the
  field inside it changes that migration's checksum. No framework example does this; an app that does
  should ask before upgrading, since there is no compatibility path yet.
- **Sections now start closed.** `Section(...)` defaults to `collapsed=True`. Write `collapsed=False` on a
  section that should start open; `collapsed='empty'` and a plain `('Title', fields)` pair keep their meaning.
  Related, Html and Chart rows and Other start closed too; on a new record a row that holds a required field
  starts open.
- **Main no longer holds tables.** A Table is its own block: `Main('lines')` in the main zone or
  `TableSection('lines')` (or the bare name) as a row of more information. `Main(fields, 'lines')` keeps working
  and reads as `Main(fields)` followed by `Main('lines')`. In a declared layout, a Table no block names is now a
  closed `TableSection` after Other instead of joining the primary area; name it in `Main(...)` to keep it open.
- **Wrong layouts are ignored with a warning.** A wrong `Meta.layout` item no longer stops the registry: it is
  left out, the rest is used, and a warning naming the model and the item is logged once (`evlet.layout`) and
  listed on the Controls overview. Tests that expected a `ValueError` from a layout should read
  `Registry.layout_warnings`. The removed `Tab` and `Meta.tabs` still fail.

### Added

- **`@release.exit`.** A hook that runs when a move leaves the released set (from a
  `release=True` step to one that is not), after the snapshot and `@state.exit`, before the state
  changes ([states-actions.md](docs/states-actions.md#hooks)).

- **`TableSection(name, *, collapsible=True, collapsed=True, panel=True)`**, exported from `evlet`: a Table as a
  row of more information with its title bar, total line and totals; `'empty'` is closed while it has no rows
  ([docs/ui.md](docs/ui.md#record-layouts)).
- **Several mains.** `Main(fields, title=None)` may be used any number of times, anywhere in `Meta.layout`; every
  Main is drawn open in the order declared, never collapsing. A titled one shows a small heading; an untitled one
  after the first is named by the model's label and its number ("Invoice 2").
- **`record_layout` on every model**, with each block's stable `name` and `"main"`, and `"heading": true` on a
  titled main section in `layout` ([docs/model-engine.md](docs/model-engine.md#http-api)).

### Changed

- **The State field is reserved as `docstate`.** Every document names it the same way, so lists,
  boards, rules, filters and stored settings read it alike. It shows as "Status" unless it declares
  a label (`State(..., label="Stage")`), and a field named `docstate` that is not a State fails at
  declaration too. The Playground's project State moved with app migration `0021_project_docstate`,
  with its stored Controls settings. The Background and Document Lifecycle Playgrounds have no
  migrations: delete their `.data/*.sqlite3` demo databases and start them again. testCRM's deal
  and lead and the amendment example's quote use `docstate` too; the deal and the quote keep the
  label Stage ([docs/states-actions.md](docs/states-actions.md#declaring-a-state)).

- **Process states inside a release.** A move between two `release=True` steps (an invoice
  going unpaid, overdue, paid) is a move within the release: unless its values or hooks change
  versioned content, it makes no release, takes no snapshot, keeps its saved results (no
  recalculation, no formula version check; `"recalculate": true` with it is refused with 409)
  and passes a closed period, since it changes no versioned content. Only a
  release exit snapshots the release. `@state` and `@state.exit` still run on every move
  ([states-actions.md](docs/states-actions.md#moves-within-the-release)).
- **Locked steps keep their colour.** A `lock=True` step that declares a colour draws as its
  coloured pill with a small lock, on the record, in lists and on board cards. A locked step
  without a colour and a cancelled step draw as before.

- **A block's kind decides its zone.** Every `Main` is the main zone; every other block is more information,
  wherever it stands in the layout. The first-Main and one-Main rules and the eight-group limit are gone (a layout
  has at most twelve blocks; more are ignored with a warning).
- **Fields no block names** go to one last Section labelled Other, which starts closed, and Tables no block names
  follow it, each as a TableSection.
- **The row editor** lays out a row model's `Meta.layout` with the same rules: its Main groups open, its sections
  as closed rows.
- **Controls Form layout overrides** saved before a field went, or written wrong, still apply: each orphaned or
  wrong item (an unknown field, a field placed twice, a bad option, an empty section, an unknown side panel name)
  is left out and listed as a problem, as rule overrides are; saving one is still refused. Fields a Controls
  layout leaves unplaced now go to Other, which starts closed, instead of to its last section.


## 0.4.9 (15-11-2026)

### Fixed

- **Mod+S from a select no longer does nothing.** With the focus on a select, tags, image or link
  field that still showed an error from the server, Ctrl/⌘+S silently did nothing while the Save
  button saved. Mod+S now stops only when committing the text being typed fails, and then says
  "Not saved. Check the highlighted values." and keeps the focus in the field; otherwise it saves
  as the button does. A field's change handler cancels the change event when its commit fails, and
  `commitTyped()` (`ui/shortcuts.ts`) reads that instead of `aria-invalid`.
- **Create recovery opens the record that was created.** After a lost create, a retry with
  corrected values got 409 and the form kept the corrected values, so the record the first request
  created could not be opened from it. The create receipt now keeps the values first sent under its
  key (`CreateAttempt.original`); after that 409 the browser sends them again under the same key, the
  server replays the created record, and the form opens it. The corrected values are kept as the
  browser's draft of a new record, offered by New, and a message says they were not applied
  ([docs/ui.md](docs/ui.md), Unsaved changes). The 23-hour retry window and account checks are
  unchanged.
- **Backups, installation and upgrades flush files on Windows.** Copied database files, staged
  installation files and prepared upgrade environments were flushed through read-only handles,
  which Windows refuses (fsync needs write access there). They are now flushed through one helper,
  `evlet.writes.sync_file`, that opens the file for reading and writing without truncating it.
  Attachment storage flushes its directory through `sync_directory`, which skips directories on
  Windows. The Windows CI job runs the new `tests/test_file_sync.py`.
- **A create answers as its replay does.** A first `POST /api/{model}` and an `Idempotency-Key`
  replay of it are built by one helper, so they carry the same body, ETag and `_calculation` stamp;
  a replay adds only `Idempotency-Replayed: true` and Location. A create of a model that is not
  declarative now also returns its ETag and action availability, as its replay already did.

## 0.4.8 (15-11-2026)

### Upgrading to 0.4.8

- **0.4.7 was built but never published.** Its changes are listed under 0.4.7 below and are part
  of this release.

- **Module-level `Task` and `Schedule` objects in a flat app's `services/` now register.** One
  that was there unused before must be named after its app (`finance_...`) or the build refuses
  it. Moving an `AppDefinition` schedule into `services/` needs a new name: a declared schedule
  never takes over an existing one.
- **Run `evlet migrate` after upgrading.** Framework steps `0014_unsaved_versions` (draft versions),
  `0015_oidc_tickets` (company sign-in state) and `0016_activity` (the Journal tables renamed to
  Activity) change the database; `evlet upgrade` runs them.
- **The Journal is now Activity; rename it in your apps.** Replace `from evlet import Journal` with
  `Activity`, `Meta.journal = Journal(...)` with `Meta.activity = Activity(...)` (or `None`), and the
  `journal` operation in `Rule(...)` with `activity`. HTTP clients use `/api/{model}/{id}/activity`
  and read `_activity` in record details and `activity` in schema entries and events; scripts run
  `evlet activity verify`. There are no aliases: each old Python name, module, route, operation and
  command fails with a message naming its replacement; the old `_journal` and `journal` response
  keys are simply gone. Step `0016_activity` renames `evlet_journal` and `evlet_journal_hashed` in place,
  with every entry and hash, and the `journal` operation in stored Controls overrides
  ([docs/activity.md](docs/activity.md#renamed-from-the-journal)).

### Added

- **Background work in flat apps.** A flat app can declare module-level `Task` and `Schedule`
  objects in `services/`. Their handlers get the job context and database session that
  `JobQueue` tasks get, including resumable steps. Names are app-qualified (`finance_drain`) and a
  clash fails the build. Install and reload register them like `@cron`, keeping next runs and
  operator-disabled schedules; a removed schedule is disabled, not deleted. The install trust
  question lists them and says they run with full database access
  ([jobs-realtime.md](docs/jobs-realtime.md#background-work-in-a-flat-app)).
- **Optional company sign-in.** `OIDC` and `LocalAuth(oidc=...)` support an explicitly
  configured provider and immutable subject mappings to existing users. Install the `oidc`
  extra (joserfc) to enable it; local login, roles, realms and MFA remain enforced. Callback
  queries are excluded from generated proxy access logs. See [docs/oidc.md](docs/oidc.md).
- **Optional AI limits.** `AI(max_concurrent_runs=..., max_runs_per_user=...)` caps running Eva
  runs per instance and per person. Both default to no cap. Approve and Decline are never
  refused for capacity; an answered run resumes when a place frees. Stop lets a running tool
  finish and reports it before the run ends as stopped.
- **Optional PWA shell and honest recovery.** Installation caches only the files the build
  produced; app assets, private data and writes stay online. Kept drafts report their storage
  status, compare conflicting copies, and support manual copying when clipboard access is
  unavailable.
- **The browser retries creates safely.** New-record forms send an `Idempotency-Key`, so a
  create whose answer was lost is retried without making a second record.

### Changed

- **The record history is called Activity everywhere, as the UI already labels it.** `Activity`,
  `Meta.activity`, `evlet.activity`, the `activity` permission operation, `/api/{model}/{id}/activity`,
  `_activity`, the schema and event key `activity`, `evlet activity verify` and the `evlet_activity`
  and `evlet_activity_hashed` tables replace their Journal names. `Registry.activities`,
  `Policy.activity_writers`, `Business.changed(..., activity=True)`, `EventStore.publish(..., activity=True)`
  and `evlet.effects.activity_item` follow. Existing hash chains verify unchanged.

### Removed

- **The Journal names.** `evlet.Journal`, `evlet.journal`, `Meta.journal`, the `journal` operation
  (in `Rule`, `Policy` and Controls), `/api/{model}/{id}/journal` (answers 410) and `evlet journal
  verify` were removed without a deprecation release, by owner decision; each fails with a message
  naming its Activity replacement.

### Fixed

- **Closed record views release deferred visibility callbacks.** First delivery and disposal
  release the captured view, and queued observer/fallback callbacks cannot load data after close.
- **Server work stays bounded.** HTTP and tenant-startup lanes queue work for a bounded time
  (`EVLET_HTTP_QUEUE_SECONDS`) and answer 503 with Retry-After only after it; a write slot is
  taken once the body has arrived, and the body timeout counts idle time between chunks.
  Request IDs and optional aggregate metrics make overload observable. Optional exports load
  lazily and stay visible to type checkers.
- **Controls preserves concurrent edits.** Save acknowledges only submitted values, and the
  API key form can pick any active user as the owner. Layout summaries accept every supported shape,
  and orphaned overrides can be removed without weakening permissions.
- **AI tools enforce limits throughout a run.** Budget checks, approval authorization,
  durable cancellation, tool result validation and taint survive resumes and cleanup.
  Chat drafts and same-time pagination remain stable during asynchronous updates.
- **Draft writes preserve newer copies.** Conditional revisions per record prevent aborted or
  delayed writes and older record Saves from deleting newer drafts, without one record's change
  blocking another's. Committed edits are kept while another field is typed in. Callers without
  revision headers retain their existing behavior.

## 0.4.7 (built 15-11-2026, not published)

### Upgrading to 0.4.7

- **Run `evlet migrate` after upgrading.** Framework steps `0012_session_generations` and
  `0013_create_requests` add the session generation columns and the create receipts table; an
  instance with pending steps refuses to serve until they run. `evlet upgrade` runs them for you.
- **Readonly settings use their default.** A setting or preference declared `read_only=True`
  ignores any value stored before it became read only; change its default in code instead.
- **Controls list routes page.** `GET /api/_controls/users` and `GET /api/_controls/keys` return
  at most 100 entries by default; follow `offset` or `next_before` for the rest.

### Added

- **Idempotent creates.** `POST /api/{model}` accepts an `Idempotency-Key` header. A retry with
  the same key and values from the same account and credential answers the record created the
  first time (with `Idempotency-Replayed: true`), read under the caller's current permissions;
  different values with the same key get 409. Receipts are kept for a day. Framework step
  `0013_create_requests` adds their table ([request-integrity.md](docs/request-integrity.md)).

### Fixed

- **Hidden fields cannot be probed by echoing guesses.** A create or update that sends a field
  value the caller cannot read is refused whatever was guessed, instead of being dropped as an
  unchanged echo. Link filters in `Context.list` and measures check row access as HTTP does.
- **Restoring a release brings back every row.** A document with more rows than one page, and
  nested rows deleted since the release, restore completely under their original ids.
- **Discovery describes nested and sectioned documents.** Read and write schemas cover child
  rows at every depth, section rows and the row-change sets the server accepts
  ([request-integrity.md](docs/request-integrity.md)).
- **`evlet upgrade` stages the new release and covers every instance of a project.** pip installs
  into a copy of `.venv`, and the live environment changes only after every affected instance is
  planned, stopped and backed up. `--all-instances` upgrades instances that share the
  environment together; one without a service is migrated but not started. A failure keeps
  the previous environment and a recovery record in `.evlet-upgrade.json`.
- **SQLite backups and restores cover the whole database set.** `evlet backup`, Controls
  backups and installation backups copy all four SQLite files from one snapshot with a
  checksummed manifest; a restore no longer deletes the live sessions, logs and Eva files.
  Interrupted installations and restores are journaled and replayed by `evlet migrate`.
  Restoring over a damaged or incomplete set keeps its files and goes ahead. Idle
  connections and the log retry backlog are bounded, and key rotation takes an
  interprocess lock ([persistence-recovery.md](docs/persistence-recovery.md)).
- **Ending sessions revokes them in the main database.** Sessions and two-step tickets carry the
  account's session generation, which ending a person's sessions moves on, so a session or ticket
  kept in the sessions file cannot be used again. Framework step `0012_session_generations` adds
  the columns: run `evlet migrate` after upgrading.
- **Controls lists every user and API key.** The Users and API keys pages search and filter
  on the server and load more past the first page, instead of stopping at 100 users or 200
  keys. `GET /api/_controls/users` and `GET /api/_controls/keys` take paging and search
  parameters ([controls.md](docs/controls.md)).
- **Browser record and link caches are bounded.** Recent cells use approximate JSON budgets;
  active views retain their cell identity and receive updates after cache eviction. Renamed
  links refresh held labels, and link sources release their listeners and timers when the
  session ends. A successful save is applied even when a later read of the same record fails.
- **Model screens preserve work across asynchronous completion.** Lists discard stale measure
  responses, disposed records and report previews stop loading, and Ctrl/Command+Enter commits
  active text before saving. Narrow create footers keep the form visible.
- **Controls network exports preserve both restrictions.** Exported code keeps the intersection
  of application and Controls IPv4/IPv6 networks. Disjoint restrictions refuse export instead
  of becoming unrestricted; reconcile them before resetting the override.
- **MCP record schemas accept framework response metadata.** Discovery's read schema
  describes the annotations returned with documents, including state moves and journal
  summaries. Create and update schemas retain their strict input validation. The official
  client smoke test exercises state changes through `change_state`.
- **Combined Controls changes honor API-key revocation.** A role, password or active-status
  change sent with `"sessions": "end", "revoke_keys": true` revokes keys in the same
  transaction. Keys remain kept by default.
- **Readonly settings and action inputs are enforced on the server.** App settings,
  personal preferences and typed action inputs declared `read_only=True` reject caller
  values, including unchanged values and null resets. Browser forms omit those values.
  Readonly settings and preferences always use their declared default, ignoring a value
  stored before they became read only, and action inputs use server defaults. Trusted
  Python action calls can still supply server-owned inputs.

## 0.4.6 (13-11-2026)

### Upgrading to 0.4.6

- **One state manager replaces the old lifecycle.** `evlet/statemanager.py` holds a document's
  State: its steps, the rules between them and its hooks. The old forms are removed outright, with
  no aliases and no deprecation release, by owner decision. A model that still declares
  `before_close`, `changed`, `check_lifecycle` or an undecorated `validate()`, or sets
  `confirmable` or `track_changes`, fails when the class is created with a message naming the
  replacement. See [docs/states-actions.md](docs/states-actions.md) and
  [docs/document-lifecycle.md](docs/document-lifecycle.md).
- **Apps that use `confirmable` must move to a State.** Declare draft, a locked release step and a
  final cancelled step with rules, as the Lifecycle Playground does. Framework step
  `0011_state_manager` then converts the rows of `evlet_document_lifecycle` and
  `evlet_document_revisions` and backfills v0 for records already in a release step.
- **Rewriting a State.** `State(("draft", "issued"), moves=(Move("draft", "issued", "Issue"),),
  locked=("issued",), final=(...), voidable=(...))` becomes `State(State.Step("draft"),
  State.Step("issued", lock=True), rules=(State.Rule("draft", "issued", "Issue"),))`. Routes,
  `context.move()` and `_moves` now name a rule by its key, which defaults to `<from>_to_<to>`;
  give each rule `key=` to keep the old move URLs (`key="issued"`). `roles=` becomes `by=`;
  `system=True` becomes `by=()`. A `colors=` map moves onto each step's `color=`.
- **Hooks.** `Move(..., run="m")` becomes `@state("to")` on `m`; `before_close` becomes
  `@state.exit(...)` or `@validate`; `changed()` becomes `@state(...)` or a job queued from a hook;
  `Model.validate()` (also on Dialogs, Slips and Reports) and `@validate.confirm/.cancel` become
  `@validate`; `@action.confirm/.cancel` become `@state(...)` and `@state.exit(...)`.
- **Corrections.** Void is a final step reached by a rule, usually with `remark="required"`.
  Revise and unpost become a rule back (Reopen); repost becomes moving into the posting state
  again. `Rule` operations `void`, `revise`, `unpost`, `repost`, `confirm`, `cancel` and `reopen`
  are gone: a rule's `by` and update permission decide a move. Remove them from `permissions`,
  Controls overrides and `ApiScope.actions`.
- **Renamed.** `editable_when_locked=True` is now `versioned=False`.
- **Database.** A Select may become a State, and step colours may change, with `AlterField`
  alone; no data moves. The Playground's `0020_project_state` does this for Project.

### Removed

- `Move`, and `State(choices, moves=, locked=, final=, voidable=, cancelled=)`.
- `confirmable`, `track_changes`, `lifecycle_labels`, `Meta.revisable` with `revises` and
  `revised_by`, `Naming(assign_on="confirm")` (use the state's name).
- The routes `/confirm`, `/cancel`, `/reopen`, `/void`, `/revise`, `/unpost`, `/repost`,
  `/revisions`, `/snapshot` and the lifecycle `/diff`, with their `Context` methods, detail keys
  (`_lifecycle`, `_lifecycle_actions`, `_void`, `_revise`, `_unpost`, `_repost`) and schema keys
  (`lifecycle`, `voidable`, `revisable`, `unpostable`, `state.states`, `state.moves`,
  `state.locked`, `state.final`, `state.voidable`, `state.cancelled`).
- `context.document()` and `BoundDocument`, `context.record_approval()`,
  `context.lifecycle_execution`, `context.reference_effect()`, `check_lifecycle`, `before_close`,
  `changed()` and `Change`, `@validate.confirm/.cancel`, `@action.confirm/.cancel`,
  `Model.validate()`, and the record page's Revisions part (`revisions` in `Meta.panel`).
- `evlet/lifecycle.py` and `evlet/corrections.py`. `evlet/states.py` is now `evlet/guards.py`
  (internal). `docs/lifecycle-specification.md`.
- Unpost and repost audit rows, and the unpost dependents check (it returns with restore).

### Added

- `State(*steps, rules=(), default=, show=)` with `State.Step(key, label, color=, lock=,
  release=, final=)` and `State.Rule(from_, to, label, key=, by=, when=, remark=, ask=, primary=,
  reject=)`. `by` takes role names and `F("field")` user fields. `State.Remark(mode, label=,
  required_when=)` asks for a remark.
- Releases: entering a `release=True` step, or `POST /api/{model}/{id}/release` (`release`
  permission), makes a numbered version when the content changed; `@release` runs then. Snapshots
  are lazy and drift is detected. `_version` in details; `GET .../versions`, `.../versions/{n}`
  and `.../versions/{a}/diff/{b|current}`. Framework step `0011_state_manager` converts
  confirmable lifecycle and revision rows and backfills v0 for records already in a release step.
- Restore: `POST /api/{model}/{id}/restore` with `{version, remark}` (`restore` permission, unlocked
  steps only) writes a release's content back as a new change, re-creating deleted rows under their
  ids; it is refused while other records link to the document.
- Rules on an instance: Controls overrides of kind `state` (a step's label and colour) and `rule`
  (change or turn off a code rule by key, or add one, with conditions as expression text), checked
  on save as a whole rule set, compiled once per config version; orphans are ignored and reported.
- Approval levels: `State.Rule(..., levels=(State.Level(by=, when=, pending=), ...),
  self_approve=)` moves once the last level that applies is approved; each approval is an
  `approved` journal entry. `reject=True` rules are for the waiting level's approvers.
  `_moves` carries `level`, `pending` and `can_approve`; `GET /api/{model}?awaiting=me` lists what
  the user may approve now.
- The hooks `@validate`, `@state(...)`, `@state.exit(...)` and `@release`, with `self.is_new` and `self.before` inside them.
- `POST /api/{model}/{id}/moves/{key}` with `{"remark": ..., ...values}`, and
  `context.move(model, id, key, *, remark=None, **values)`. A missing required remark is 422
  `{"remark": "<Label> needs a remark"}`; an unknown key is 404 `Move not found`.
- `_moves` items carry `key`, `primary` and `remark`; the schema's `state` entry has `steps` and
  `rules`.
- `evlet_journal` gains nullable `rule`, `remark`, `level`, `base` and `rules_version` columns. A
  `moved` entry records the rule key and the remark, shown to readers of the State. The hash covers
  these only when set, so existing chains verify unchanged.
- The Playground's Project has Start and Complete rules; Complete checks in `@state("done")` that
  every task is done.

### Changed

- `Effect(on=...)` must name a `lock=True, release=True` step that is not the default. Rows post
  when the record enters `on` and are reversed when any rule leaves it, before `@state.exit`
  hooks; `reverse` is required whenever a rule leaves `on`. `Recompute` keeps the saved results of
  records with live postings and of records that posted and are in a final state.
- The `change_state` tool takes `{model, id, rule, remark, values}`. A move into a final step is in
  the destructive confirmation group for MCP clients and Eva write confirmations.
- The record page asks for a rule's remark in the move dialog and reads a cancelled look from a
  final step coloured `rose`, never from state names.

## 0.4.5 (13-11-2026)

### Upgrading to 0.4.5

- **Sites on PostgreSQL: stay on 0.4.4.** 0.4.5 runs on SQLite only, and `evlet upgrade` and app
  pins such as `evlet>=0.4.3,<0.5` pick it up on their own. Before upgrading a site whose app builds
  a `PostgreSQLDatabase`, pin `evlet==0.4.4` in that app (or in the environment that runs it) and
  keep it there until its data has moved to SQLite. On 0.4.5, `from evlet import PostgreSQLDatabase`,
  a PostgreSQL DSN given to `Database(...)` and `Instance(database="postgresql")` each stop at
  startup with a message that names 0.4.4 as the last version supporting PostgreSQL. SQLite sites
  upgrade as usual.
- **PostgreSQL is removed.** SQLite, with the four-file layout and fair write line-up from 0.4.3,
  is the only built-in database. `evlet.PostgreSQLDatabase`, the `evlet.postgres` and
  `evlet.postgres_schema` modules, the `evlet[postgres]` extra, `requirements-postgres.lock`,
  `docs/postgresql.md`, and the `--postgres` option of `scripts/benchmark.py` and
  `scripts/benchmark_hierarchy.py` are gone. This removal skips the usual deprecation release:
  it is an owner decision for 0.4.5.
- **Apps and tools that import `evlet.postgres` or `PostgreSQLDatabase` must stop.** Remove the
  import and the code path that builds a PostgreSQL database. For example, an app CLI option such
  as Finance's `EVLET_FINANCE_POSTGRES_DSN` must be dropped, along with any `psycopg` dependency
  the app added for it. The Playground no longer reads `EVLET_POSTGRES_DSN`.
- **SQLite instances need no migration.** Stored data, schema and migration checksums are
  unchanged. A test opens a database written by 0.4.3 and checks that nothing in it changes.
- **Moving data off PostgreSQL.** An app that ran on PostgreSQL in 0.4 should export its records
  (for example through the HTTP API) into a new SQLite instance before
  upgrading, or stay on 0.4.4 until a PostgreSQL adapter exists again.

### Changed

- **A query builder in front of the database.** Framework code describes what it reads and writes
  with `evlet/qb.py` (select, insert, update, delete, upserts, conditions, joins, aggregates,
  windows) and runs it with `connection.run(statement)`. A dialect compiles the statements to SQL;
  SQLite (`evlet/sqlite.py`) is the one dialect. Schema changes go through named connection methods
  (`inspect`, `create_table`, `set_required`, `ensure_table`, `make_append_only`, `guard_id` and a
  few more), and migrations compare models against one neutral table shape. PostgreSQL, MariaDB or
  another database can be added later as a dialect: a compiler, a connection class and a `Database`
  subclass, passed explicitly where the app builds its database. See
  [docs/database-adapters.md](docs/database-adapters.md). The query builder and the adapter
  interface are provisional.
- **Every framework module is on the query builder:** the record API, queries, migrations, row
  scopes and record helpers, accounts and sign-in, Controls and customization, jobs, events, mail,
  connectors and tools, Eva and assistants, reports (measures), printing, storage and the rest.
  Framework tables are `TableDefinition`s created with `connection.ensure_table`. The instance
  tools (backup, restore, install, `evlet journal verify`, the tenant catalog, the Administrator
  checks of `evlet serve` and `evlet site`) open SQLite files with small file tools in
  `evlet/writes.py` and run query builder statements on the connection they get.
  `tests/test_query_builder_boundary.py` fails on SQL text anywhere outside the dialect.
  Query plans and the number of statements per operation are unchanged.
- `Column(referenced_column=...)`: a framework table's reference may point at a key other than
  `id` (the tenant catalog's domains point at tenants by slug).
- `database.logs.add(store, statement)` (the batched log writes) takes a query builder statement
  instead of SQL text and values.
- **Conformance tests.** `tests/test_database_adapter.py` is the checklist a new dialect must pass:
  every query builder statement and condition, value round trips, exact amounts, foreign keys, ids,
  the table shape, every schema change, framework table rules, append-only tables, the id guard,
  error mapping, busy writers, savepoints and rollback, and a database written by 0.4.3.
- Internal helpers changed shape. They lost their `postgres` argument (for example
  `ledger.add_triggers`, `identity.add_id_guard`, `identity.check_ids`, `naming.add_columns`,
  `audit.add_columns`, `journal.ensure_table`, framework step functions).
  `Database.columns(connection, table)` is now `connection.columns(table)`.
  `SqlQuery.where()` and `ordering()` return query builder objects, and `Policy.scope()` returns a row
  scope as a condition. The text forms (`SqlQuery.where_sql`, `ordering_sql`, `reference_sql`,
  `Policy.scope_sql`) and `evlet.sqlite.compile_condition` are removed. These are internal names; apps
  that used them build a statement with `evlet.qb` and pass the condition to `.where(...)`.
- New SQLite databases write the CREATE statements of framework tables and the append-only guards
  of `evlet_journal`, `evlet_audit` and `evlet_document_revisions` in a slightly different text with
  the same rules. Existing databases keep theirs.

## 0.4.4 (13-11-2026)

### Added

- **Formula helpers: `choose`, `isin`, `is_empty`, `has_value`, `least`, `greatest` and
  `absolute`** (from `evlet.calc`). `choose(F("stage"), {"won": 100, "lost": 0}, default=10)`
  replaces a chain of nested `when()`, and `F("status").isin("new", "failed")` replaces
  several `==` joined with `|`. `is_empty(x)` and `has_value(x)` replace `x == None` and
  `x != None`, which needed `# noqa` comments. Each helper builds exactly the formula of its
  long form, so rewriting a model with them changes no formula hash and needs no
  recalculation. The testCRM deal's stage probability now uses `choose`. See
  [docs/finite-calculations.md](docs/finite-calculations.md#helpers).
- **`evlet restart <instance>` checks before it restarts.** On a server set up with
  `evlet setup --host --apply`, it checks that the instance loads, its apps match `apps.lock`
  and import, its routes resolve, no framework or app migration is pending, and the
  `evlet-<instance>` unit serves this instance. Only then does it show and run
  `sudo systemctl restart`, wait for `/health` and say the site is back up. When a check
  fails, the running service is left alone; pending migrations are refused with
  `Run evlet migrate <instance> first`. When the site does not come back in 30 seconds, it
  prints the last 20 journal lines. `--check` runs the checks only, `--yes` skips the
  question, `--service` names another unit and `--timeout` changes the wait
  ([docs/cli.md](docs/cli.md#restart-a-site-safely)).
- **`evlet upgrade <instance>` moves an instance to a newer Evlet.** It runs pip in the project's
  `.venv`, prints `evlet migrate --plan`, and after one question runs `evlet backup`,
  `sudo systemctl stop`, `evlet migrate` and `evlet restart --yes`. Every step after pip runs as
  its own `.venv/bin/python -P -m evlet` process, so none mixes old and new code. On 0.x it stays
  within the current minor (0.4.\*); `--to VERSION` picks another. When a step fails it prints
  the rollback commands ([docs/cli.md](docs/cli.md#upgrade-evlet-on-a-server)).
- **`evlet --version`** prints the Evlet version and, inside a project, the one in its `.venv`.
  When the two differ, every project command says so before it runs with the `.venv` one.
- **`evlet migrate --plan` says `Planned with Evlet X`.**

### Changed

- **Roles that open Controls must use two-step sign-in.** A new Controls setting,
  `security.controls_two_step`, is on by default: every desk role other than admin with "Opens
  Controls" turned on must use two-step sign-in, as admins already do. Only an admin can switch
  it off, in Controls > Security. See [Security](docs/controls.md#security-rules).
- **Passwords set by a role that is not admin are named in the audit log.** A Controls role can
  still set the password of someone who is not an admin, but the audit row now reads
  `Password set by <username> (role <role>), who is not an admin`. Admin accounts stay refused.
- **Hints say `evlet restart`.** `evlet host add` and `host remove` with `--routes-only`, and
  `evlet proxy --write`, now suggest `evlet restart <instance>` instead of
  `sudo systemctl restart`.
- **Naming-series conditions run on the formula evaluator.** A condition such as
  `total >= 250000 and status == "sent"` is still parsed by the same rules with the same error
  messages, but it now compiles to finite-v1 expression nodes and runs on the finite-v1
  evaluator, instead of a third evaluator of its own. Every condition decides exactly as
  before; a test compares both over many conditions and records. Nothing to change.
- **`evlet controls grant` keeps the allowed networks set in Controls.** It used to clear them
  every time and only its output said so. Now it clears them only with `--clear-allowlist`. When
  networks remain, it lists them, and on an SSH session it says whether the address you
  connected from is outside them and you are still locked out. **What to change:** if you rely
  on the command to reopen Controls from anywhere, add `--clear-allowlist`
  ([docs/controls.md](docs/controls.md#access)).

- **Personal mailboxes reach only public mail servers.** A mailbox a person connects with a
  password must use a public address, SSL/TLS or STARTTLS, and the standard mail ports. Private
  ranges such as 10.x, 192.168.x, 100.64.x and fc00::, and servers on this machine, are refused
  with a message that says to ask an admin. The check also runs on every sync and send.
  **What to change:** if people used a mail server on a private network for their own mailbox,
  an admin now sets it up as an Email sending or Email receiving connector in Controls. Admin
  connectors still accept private addresses. `evlet.connectors.safe_address` takes a new
  `public=True` argument for addresses typed in by people who are not admins.
- **The shared formula fixtures check results, not internal counters.** The browser and
  server engines must still agree on values, states, causes, rule states, Link lookup
  requests, refused commands and which results changed. They no longer have to evaluate
  formulas in the same order or count the same steps. Nothing changes for apps.
- **The browser formula engine is smaller.** `FiniteDocument` no longer has `explain`,
  `subscriptions`, `moveRow`, `replaceRows`, `sources`, `observeTable` or `rebase`, and Python's
  `calc.Document` no longer has `move_row` or `rebase`. No app or framework code called them.
  The browser also stops hashing each plan again with its own SHA-256 code; it still checks
  the plan's shape, and the server still refuses a save made against a different plan. Code
  that called one of these methods directly should rebuild the session instead (after a save,
  for `rebase`) or use `addRow`, `removeRow` and `reorder`.
- **Formula batches no longer copy the whole document.** Both formula engines used to copy
  every row and result at the start of each batch so a failure could be undone, which made
  each keystroke on a large document cost more. Every command now checks its input before it
  changes anything, so a refused command still changes nothing. What changes: if code inside
  a `batch` callback throws after some commands ran, those commands are now kept and settled
  before the error is raised again, instead of being undone. If a batch cannot settle (an
  engine limit), the document refuses further commands, and an open record starts a new
  calculation session. Apps only call these engines through records, so nothing changes for
  them.
- **Eva asks before every change once a chat has read stored data.** Records, journals,
  reports and files can hold text written to steer Eva. After a chat has read any of them,
  every create, update, move or action asks first, even when Controls → AI → Eva says "Never
  asks" for that kind of change. Scheduled tasks skip such changes. A chat that only creates
  records follows the settings. See [When Eva asks first](docs/eva.md#when-eva-asks-first).
- **`change_state` moves State documents.** It now takes `{model, id, to, values?, reason?}` and
  calls `POST /api/{model}/{id}/moves/{to}` with every role, guard and state check, so Eva and MCP
  clients can post a document or move a record. For confirmable documents `to` is `confirm`,
  `cancel` or `reopen`. Clients that sent `operation` send `to` instead. See
  [tools.md](docs/tools.md#tools).
- A tool approval is no longer requested for a field the role can't write: the call is refused
  at once, as the route would refuse it.

### Fixed

- **A backup code works only once, also under a race.** Two sign-ins sending the same backup
  code at the same moment (on PostgreSQL, say) could both succeed. The remaining codes are now
  written back only if nobody changed them since they were read, like app codes.
- **Connector commands after logout say you're signed out.** `evlet describe` and `evlet mcp`
  with a removed session file printed a raw `[Errno 2] No such file` error. They now say you're
  signed out and show the `evlet login` command to run; `evlet logout` again says you're already
  signed out.
- **The upgrade docs mention `evlet backup` and `evlet restore`.** `docs/app-upgrades.md` still
  said there was no restore command. It now shows both commands and how to go back after a
  migration.

- **The draft preview no longer shows records you can't read.** `POST /api/_draft/{Model}`
  returned the id behind a Link or Reference even when a row rule hid that record, while a
  normal read showed it as empty. The preview now empties them the same way, and so do
  calculated Link and Reference values on record responses. All these read paths share one
  check, `Policy.hide_unfollowable`.
- **A formula over a `Query` source respects the source's row rule.** A calculated field that
  reads a source model the role can only partly see (a row rule) is no longer shown to that
  role, since it was built from rows the role cannot see. Fields over child tables and Link
  lookups already worked this way. Roles with a row rule on a source model may now see fewer
  calculated fields.
- **Trusted code no longer decides what callers may read.** The read checks for calculated
  fields were cached per role only. When a job, a schedule or start-up code checked a field
  first, a later request reused that answer, even for a field built from a `Meta.api = None`
  model that requests may not reach. Requests and trusted code now get separate answers.
- **A PDF render no longer blocks saves.** Printing a record and the designer's preview read the
  record first and render with no write transaction open. Before, the render ran inside the main
  file's write transaction, so a heavy PDF made everyone else's saves wait or fail with Busy.
  File a copy now keeps the PDF in a short write afterwards that checks `update` and `print`
  again, and answers 409 when the record changed while it was printing.
- **An idle job worker no longer writes.** Each pass first reads whether a job, an expired lease
  or a schedule is due, and skips both writes when nothing is. When something is due, ticking
  schedules and claiming the next job share one write transaction instead of two. A queued job
  is still picked up on the next pass, and `wake()` still starts it at once.
- **Opening kept unsaved changes is a read.** `GET /api/_unsaved/{model}/{id}` no longer opens two
  write transactions. It writes only when an entry can no longer be used and is removed.
- **Mention emails on PostgreSQL.** A mention that should send an email now sends it. The
  PostgreSQL adapter did not return the new inbox row's id, so every mention email was skipped
  without an error. SQLite was not affected.
- **Eva's provider client no longer follows redirects.** A redirect from the AI provider (or
  from the Controls connector test) is now an error, so the API key is never sent to another
  address.
- **One rule for kept results.** The save, the draft preview (`/api/_draft`), a record's detail
  and a trusted Session settle now use one internal rule to decide whether a saved document
  keeps its stored results. Before, the preview and the detail left out confirmed and
  cancelled confirmable documents, so they could show recalculated values (for example a price
  read through a Link that changed after confirmation) that the save would not keep. A trusted
  Session write still keeps only posted results, as before; the reason is written next to it.
- **Slips, report filters and dialogs refuse finite expressions.** They run the string rules and
  have no finite plan yet, so `applies_when=` and the other finite rules were silently ignored and
  `compute=F(...)` failed with a server error when the form was checked. Declaring one now raises
  `ValueError` when the class is defined, naming the field and pointing to `visible_if`,
  `required_if`, `read_only_if` and `compute='...'`. Move any such field to the string rules.

### Upgrading

- People in a role that opens Controls (not admin) who have not set up two-step sign-in are
  asked to set it up at their next sign-in, the same flow admins use. Their current browser
  sessions stop working until they sign in again; API keys keep working. This needs the
  instance to keep secrets (a secret key and the cryptography package); without them nothing
  changes. To keep the old behaviour, an admin switches off "Roles that open Controls" under
  Controls > Security > Two-step sign-in.

## 0.4.3 (12-11-2026)

### Added

- **Public websites from app frontends.** A sub-host whose root frontend has `auth=None` is a
  public host. It serves only the site's own files and the `public=True` service endpoints its
  API scopes list. `/login`, `/api/auth/session` and the rest of `/api`, `/_/...`,
  `/.well-known/...` and `/health` answer 404 there, every refusal looks like the site's own
  missing page, and pages carry no `evlet-config` block, so nothing names the instance, its
  application or its version. The site owns every other path, `/docs` and `/assets` included.
  See [Public websites](docs/routing.md#public-websites).
- **`Frontend(..., routing="pages")`** for multi-page static sites: `/about/` serves
  `about/index.html`, `/pricing` serves `pricing.html`, the other form redirects (301) to the one
  that exists, and an unknown path gets the frontend's `404.html` with status 404. `"app"` is the
  default and keeps the single-page behaviour. See [Multi-page sites](docs/routing.md#multi-page-sites).
- **More file types for static frontends:** `txt`, `xml`, `webmanifest`, `pdf`, `gif`, `avif` and
  `woff`, so `robots.txt` and `sitemap.xml` are served. HEAD works for pages and files.
- **`Frontend(..., suggested_host="www")`.** When `evlet install` adds the app to an instance with a
  domain, it offers `www.<domain>` or your own domain and writes the `Host(...)` line into
  `routes.py`. `--yes` takes the suggestion and `--no-host` skips it.
- **`evlet host add | remove | list`.** `host add acme www.example.com --root site.www` checks DNS,
  edits `routes.py` safely, rewrites the Caddy site and, with `--apply`, installs it, reloads Caddy
  and restarts the service. `--routes-only` suits Caddy with on-demand TLS. See
  [Serve a website on its own host](docs/cli.md#serve-a-website-on-its-own-host).
- **`Host(root="app.frontend")`** names a frontend by its id, so `routes.py` needs no import.
- **Four SQLite files per instance.** `data/database.sqlite3` keeps records, the audit trail, the
  journal, jobs, accounts and settings. Sign-in sessions, two-step tickets and sign-in attempts
  move to `sessions.sqlite3`; the tool-call log, public rate counts and proxy header notes to
  `logs.sqlite3`; Eva's chats, messages, files, usage and tasks to `eva.sqlite3`. All four use
  WAL, and a write locks only the file it changes, so a long job no longer holds up sign-in, the
  tool log or Eva. SQL names tables as before. `database.transaction(store="sessions")` (or
  `"logs"`, `"eva"`) writes one side file only. See
  [Busy writing on SQLite](docs/performance.md#busy-writing-on-sqlite).
- **Writers take turns.** Within a process each file has a line of writers: requests first, in
  order, and a waiting job step goes next once it has waited 0.25 s, so jobs are never starved.
  A resumable job gives up its turn after every step, and while people are writing it rests as
  long as each step, so it gets about half of the file's time. With a job writing in 0.1 s
  transactions, eight people completed 42 saves in 20 s on 0.4.2 (16 failed with "database is
  locked") and 768 on 0.4.3 with none failed, against 779 with no job at all. The wait limit stays 5 s.
- **Slow write warning.** A write that holds a file longer than 1 s (`Database.slow_write`) logs
  a warning naming the request or the job.
- **Batched counters.** API key last use, AI assistant call counts and proxy header notes are
  saved by one background thread about every 250 ms, and on shutdown.
- **Delayed and follow-up jobs.** `Context.enqueue(..., run_at=...)` delays a job, and
  `JobContext.follow_up(tx, payload=None, *, run_at, key=None)` queues a job's next run in its
  own transaction with the same identity. See [Follow-up runs](docs/jobs-realtime.md#follow-up-runs).
- **`evlet backup` and `evlet restore`** copy and put back an instance's four files as one set.
  Restore asks for the instance name (or `--yes NAME`), keeps the files it replaces, and also
  takes a single-file backup from 0.4.2. See [Back up and restore](docs/cli.md#back-up-and-restore).
- `evlet.writes.data_files(path)` lists an instance's database files, and `evlet.writes.connect(path)`
  opens a main file with the others attached, for tools that open SQLite themselves.
- `scripts/busy_queue_benchmark.py` and `scripts/benchmark_busy_writes.py` measure saves while a job writes.

### Changed

- **The built-in System Administrator's username is now `admin`**, not `administrator`. Its full
  name stays "System Administrator". `evlet migrate` runs the new step `0009_admin_username`,
  which renames the 0.4.2 account and keeps its password, email and two-step sign-in. An instance
  with an active admin already named `admin` (common before 0.4.2) keeps that account as the
  Administrator, and the 0.4.2 `administrator` becomes an ordinary admin, disabled when it never
  had a password. Any other account named `admin` stops the step until it is renamed. Sign in,
  `evlet users set-password <instance> admin` and `evlet users set-email <instance> admin` use
  the new name ([docs/app-upgrades.md](docs/app-upgrades.md#from-042-to-043)).
- **Caddy refuses a `Host` that differs from the TLS server name.** `evlet proxy --caddy` starts
  with a global options block that turns on `strict_sni_host`. `evlet setup --host --apply`
  installs it as `/etc/caddy/evlet-global.caddy` and imports it on the first line of the
  Caddyfile; if your Caddyfile has its own global options block, it asks you to add the option
  there. The nginx output answers such a request with 421. Run `evlet setup ... --host ... --apply`
  again to update an existing site.
- `evlet proxy` no longer refuses `/controls` and `/docs` on a public host; the instance answers
  them with the site's page or its 404.
- Framework step `0010_split_files` moves the tables on `evlet migrate`, after the backup, on the
  staged copy. It checks row counts before dropping each table from the main file, is safe to run
  again after a crash, and stops early when the disk is short. A no-op on PostgreSQL. See
  [From 0.4.2 to 0.4.3](docs/app-upgrades.md#from-042-to-043).
- The moved tables no longer declare foreign keys to `evlet_users` (SQLite cannot check them
  across files); Evlet removes sessions and Eva data of accounts that no longer exist at startup.
  After a crash the side files are best effort for the last moment of writes.
- `evlet migrate` backs up and stages all four files, and checks free disk space first.

## 0.4.2 (11-11-2026)

### Added

- **`CreateModel(Model, if_missing=True)`** adopts a table made before the app used migrations.
  When the table exists it is checked against the frozen class and kept with its rows; a
  difference fails the batch naming it. A plain `CreateModel` of an existing table now says to
  use the option. See [Adopting a table made before migrations](docs/model-engine.md#adopting-a-table-made-before-migrations).
- **`AlterField` can change `required`.** Making a field optional always works. Making it
  required checks every row and fails naming the first empty one, unless `fill=` gives a value
  for them. Works on SQLite (in place, inside the migration transaction) and PostgreSQL. See
  [Making a field required or optional](docs/model-engine.md#making-a-field-required-or-optional).
- **`column=False` on a field.** It leaves the field out of a list's default columns and a
  Table grid's default columns, while the form and row editor still show it and the grid's
  Columns menu can show it again. Use it for a currency source: the amounts keep showing in its
  currency, because the value still travels with each record. Display only, like `copy=`.
- **The record form previews `derive()` values while you edit.** A model with `Meta.derives`
  lists them in its schema (`derives`). When the person pauses for 600 ms, the form sends the
  draft to `POST /api/_draft/{model}` and shows the derived fields, row values and derived
  Table rows, without making them unsaved changes. Stale answers are dropped. Models without
  `Meta.derives` never ask.
- **System moves.** `Move(..., system=True)` declares a state change only the application makes,
  such as one a background job takes. It has no roles, is never offered (no button, not in `_moves`
  or the schema's `state.moves`), and every HTTP caller, API key, AI assistant, the connector and
  Eva included, gets 403 `<label> is made by the application only`. Trusted Python makes it with
  `context.move()` under all its other checks: update permission, row scope, guard, `run` method,
  validation, the Journal and the one transaction. A move with `roles=()` now fails with a pointer
  to `system=True` ([docs/states-actions.md](docs/states-actions.md#system-moves)).
- **A business context for jobs.** `job.business(tx)` in a job handler returns a document context
  in the job's transaction, acting as the job's user, as `user=<account id>` read again now, or as
  `system="<name>"` with an explicit `role=`. The role's permissions apply; a system's writes are
  recorded under no account and the Journal names it as `via`. Apps no longer need `tx._business`
  ([docs/jobs-realtime.md](docs/jobs-realtime.md#a-jobs-business-context)).
- **Actions queue jobs that run right after they commit.** `self.context.enqueue(task, payload)`
  is now documented for actions: the job is queued only if the action commits, and the worker of
  `evlet serve` is woken at once instead of at its next pass. An action that returns the receipt
  adds `_job` (`{"id", "state"}`) to its detail. `JobQueue.wake()` and `JobQueue.wait(timeout)`
  serve app workers ([docs/jobs-realtime.md](docs/jobs-realtime.md#queue-a-job-from-an-action)).
- The Background Playground (`examples/playground/background/app.py`) shows all three.
- **Built-in System Administrator.** Every instance has the account `administrator` ("System
  Administrator", role admin), created on new databases and by the framework step
  `0008_administrator` in `evlet migrate`. It starts with no password. Its username, name and
  role never change, and it can't be deactivated or deleted on any route. It passes every role
  check (models, rows, fields, actions, Controls) and still meets every data rule. Its profile
  takes only an email address for notifications, which it sets on any instance with its current
  password (audited).
- `evlet users set-email <instance> <username> <email>` sets a user's email address from the
  server shell, audited as `cli`.
- **Sign-in rules in config.py.** `Security(password_min=..., admin_two_step=..., two_step=...,
  admin_sign_in=...)`. `password_min` takes 1 to 64; 1 allows any password. `admin_two_step`
  decides two-step sign-in for admins, `two_step` for everyone else. `admin_sign_in` opens the
  sign-in page with the username `administrator` filled in, and `/login?user=NAME` fills in any
  name. New instances get the block in `config.py` with short comments.
- **First password in the browser.** The development link signs in the Administrator and opens
  "Set your password", then two-step set-up when admins need it. `POST /api/auth/password`
  sets the first password of an account that has none.
- Controls, Security shows the admin rules from config.py and a switch for two-step sign-in for
  everyone. Controls, Users marks the Administrator as built in and locks its role and status.

### Changed

- `Move` takes `system=False`, and its `roles` default is now written `roles=None`, which still
  means admin and editor. `User` gains `system=None`. Apps change nothing.
- Admin accounts follow config.py only. Controls can change the password minimum and two-step
  sign-in for everyone else in either direction (`security.password_min` 1 to 64, the new
  `security.two_step`, and `security.two_step_roles`, which no longer lists admin).
- `evlet dev` and `evlet playground` no longer create `admin` or `demo-admin`; links default to
  the Administrator. `evlet serve` prints how to set the Administrator's password instead.
  `evlet setup --host` asks for the Administrator's password only.
- On new databases the Administrator is account 1, so other accounts start at 2.

### Fixed

- **Moves and actions that link a ledger row work over HTTP.** A move `run` method or an
  `@action` that wrote a ledger row and set a Link to it (`document.posting = row.id`) was
  refused with 403 "You do not have permission for this operation", even for an admin,
  because the save checked that Link against the caller's read access and ledger models have
  no surface. Calls through `business.context()` were not affected, so tests missed it.
- **Record history shows Links properly.** A Link to a ledger row showed "Invalid amount" in
  the record page's Activity: the journal turned its integer id into a text record id, which
  the screen, reading the field as an integer, could not show. The journal now returns the
  plain integer id, as record responses do, and the schema marks such a field
  `"grouping": false` so the id shows without thousands separators. Activity also shows any
  other changed Link as the linked record's title instead of `#id`.
- **Key cards can show fields `derive()` sets.** `Meta.cards` refused a field named in
  `Meta.derives` as "not derived". Such a field is now a card like a formula's result, with the
  same formatting.
- **A value `derive()` sets that its field refuses is a field error, never a 500.** A value
  with more decimal places than the field allows, or a fraction for an `Integer`, already
  refused a save with 422, but a preview answered 500 and formulas read the refused value.
  The value is now emptied after its error is noted, so a preview returns the error and
  the save stays a 422 naming the field. On a saved record, the error on a rebuilt derived
  row is keyed by the row id the preview shows. `derive()` still rounds its own values: see
  [Derived values](docs/model-engine.md#derived-values).
- **A hidden unstored intermediate no longer stops the browser calculating.** On a model with
  `permissions`, a field with `hidden=True, stored=False` and a finite `compute=` that other
  formulas read withheld those formulas and the whole plan, so every calculated value on the
  form stayed blank until a save. When the role can read every input of its formula, the plan
  now ships with it and the browser works out every formula on the row. The intermediate is
  still never named in the schema or in any response.
- **Writing such a field reports the real error.** A write naming a hidden intermediate, or a
  result that reads it, now fails with `COMPUTED_FIELD_WRITE: this value is calculated`
  instead of "One or more values are invalid".
- An `@action` that returned a `JobReceipt` put the receipt object in `_outcome`, which could not
  be sent as JSON. It is now `_job`.

### Deprecated

- `DevSignIn(create_admin=...)` is ignored with a `DeprecationWarning` and goes in 0.5.

See [docs/app-upgrades.md](docs/app-upgrades.md#from-041-to-042) for what to do.

## 0.4.1 (10-11-2026)

### Fixed

- **Remote MCP works behind the generated proxy.** The Caddy and nginx files from
  `evlet proxy` and `evlet setup --host` refused every `/_/` path, so `/_/mcp`, the OAuth
  sign-in at `/_/oauth/*` and the mailbox sign-in return at `/_/mail/*` got 404, and a
  Claude custom connector could not connect. They now pass exactly those routes
  (`evlet.app.PUBLIC_PATHS`) and still refuse the rest, such as `/_/tls-allowed`. A test
  fails if a new `/_/` route is not in either group.
- **The on-demand TLS check answers on instances with accounts.** `/_/tls-allowed` fell into
  the MCP routes and answered 404 for every host.
- **`evlet setup --host --apply` replaces outdated installed files.** It says when the copy in
  `/etc/caddy/` or `/etc/systemd/system/` is out of date, installs the new one, reloads Caddy,
  and restarts the service when its unit changed.

### Added

- `evlet serve` logs one warning line at start-up when the installed
  `/etc/caddy/evlet-<instance>.caddy` blocks a public route, with the command to fix it.
- `evlet setup --host` never needs `--ip`. Behind NAT, a host that points at a public address
  the server cannot see as its own gets one warning line and setup goes on. It stops only for a
  host with no record, or with only private records while the server has a public address.
  `evlet proxy --check` and Controls, Routing follow the same rule (`may point here`).
- A `--ip` given to `evlet setup --host` is kept in `deploy/server.json` after a passing check and
  used by later runs. A new `--ip` replaces it.
- After `--apply` reloads Caddy, `evlet setup --host` checks for about half a minute whether
  `https://<host>` answers and prints the result. It never fails the command.
- Controls, AI, MCP: a **Check** button shows whether the public address reaches `/_/mcp`,
  with a short reason when it does not. Admins only, on demand.

### Upgrading

A site set up with `evlet setup --host` on 0.4.0 needs its Caddy file updated. As the service
user: stop the service, upgrade Evlet in the project's `.venv`, run `evlet migrate <instance>`,
then run the same `evlet setup ... --host ... --apply` command again
([docs/cli.md](docs/cli.md#serve-a-site-on-a-domain-in-one-go)). With nginx, write the file again
with `evlet proxy <instance> --nginx` and reload nginx.

## 0.4.0 (10-11-2026)

This release adds decimal places per currency with money stored at 6 places, the compact record page
without tabs, child table tools and section rows, image fields, derived values, ledger models,
workspaces, list tabs and `evlet setup` in one go. It removes the Python page API and native panels,
which the browser never used. It covers #120 to #159. Evlet is still not production ready.

### Upgrading

- **Run `evlet migrate` for each instance before you serve it.** An instance migrated with 0.3.0
  refuses to serve until you do. Stop the server first. It backs up the database, then runs the new
  framework steps `0006_fixed_ids` (a trigger on every model table that refuses an id change) and
  `0007_money_scale` (every stored Currency amount moves to 6 places, exactly), then the app
  migrations ([docs/app-upgrades.md](docs/app-upgrades.md#upgrade-evlet)).
- **Apps must allow Evlet 0.4.** Change an app's dependency from `evlet>=0.3.0,<0.4` to
  `evlet>=0.4.0,<0.5`. New apps get this by default.
- Then work through the Breaking list below. [docs/app-upgrades.md](docs/app-upgrades.md#from-03-to-04)
  has the same steps as a checklist.

### Breaking

- **Record pages have no tabs.** `Tab`, `Meta.tabs` and `Meta.default_tab` are removed. They are
  removed without the usual deprecation period, by decision of the project owner, because no apps
  built on Evlet have been released yet. Using them fails when the model is defined, with a message
  that points to `Main` and `Section`. Lay a record out with `Main(fields, *tables)` first in
  `Meta.layout` and `Section(...)` and the other blocks after it. A model without `Meta.layout` puts
  every field in the primary area, in declaration order, followed by its Tables; a layout of
  sections only uses its first section as the primary area and the others as "more information".
  Activity moves to the side column (a drawer in a narrow window); Revisions, Related and Postings
  are rows of "more information". The record address no longer takes `?tab=`, and a list's side
  panel no longer writes `?rtab=`. `record_layout` in `/api/schema` is `{"blocks": [...]}` only, with
  no `compact` key. Controls layouts no longer take a record tab order; one saved before keeps its
  sections and panel. The side panel's narrow child rows (`ChildRows`), the Key fields and Related
  side blocks, sticky record tabs and `keepTabPlace` are gone.
- **Currency amounts are stored at 6 places.** After `evlet migrate`, values still read and travel
  as before (`"12.50"`), applied migration checksums and saved calculation versions do not change,
  and the largest Currency amount is 9,223,372,036,854.775807. A `Currency` field's schema `scale` is
  now 6, the storage scale: format from `currency_decimals` instead. Apps started outside an instance
  move on startup or in `database.migrate()`. Code that rounded money with `quantize(Decimal("0.01"))`
  or `round(x, 2)` should use `round_money(value, code)` so KWD and JPY amounts are right.
- **Writes refuse amounts with more places than their currency.** For example "Use at most 3 decimal
  places for KWD". Nothing is rounded silently (see Decimal places per currency below).
- **The list board is opt-in.** A list offers the Board view only when `Meta.board` names its State
  field, such as `board = "stage"`. Apps that relied on the automatic board for every model with a
  State must set it. An old `?view=board` link opens the table. `Meta.board` on any other field fails
  registration, naming the model.
- **Python pages are gone.** The Python page API in `evlet.ui` (`PageView`, `ListView`, `FormView`,
  `Column`, `ViewRegistry`, the compiler, component contracts and page expressions) and the
  `GET /api/ui` and `GET /api/ui/resolve` routes are removed. Delete those definitions and shape the
  generated screens with `Model.Meta` (`layout`, `list_fields`, `open_in`, `panel`). An
  `AppDefinition` may still pass `views=()`; a non-empty `views` or a `ui` registry is refused at
  start-up. `Application` and `App` no longer take `views` or `ui`. Clients that called `/api/ui`
  read `/api/schema` instead. The Playground's Projects demo and Layouts pages go with it.
- **Native panels are gone.** Remove `.ts` and `.js` modules from an app's `views/` folder and the
  matching `package-data` line from its `pyproject.toml`. `native_panels` in `/api/schema` and
  `/assets/apps/...` are removed, and a build no longer runs Node for them.
- **`evlet new` is gone.** Use `evlet setup myproject --app notes --instance acme --dev`. The nested
  app layout and `evlet app <name> --legacy` stay.
- **`evlet.metadata` is gone.** `field_schema`, `label_for`, `ui_schema` and `view_for` live in
  `evlet.ui.metadata`, which is internal ([docs/api-stability.md](docs/api-stability.md#internal)).
- **`evlet.calc.Document` loses `observe`, `observe_table`, `observe_rules`, `subscriptions`,
  `explain` and `dispose`.** The server settles a document once and reads its snapshot; the browser
  engine keeps all of them.
- **A caller-supplied record `id` is refused** on every create and update path with
  `ValidationError({'id': ...})`, and HTTP POST and PATCH answer 422 on `id` instead of 403 (see
  Fixed ids below).

### Added

- **Decimal places per currency.** Each currency code has 0 to 6 places: ISO 4217 by default (AED 2,
  KWD 3, JPY 0), changed or added by an admin in Controls, Currencies (for example a client's own
  unit with 5). Finite and legacy formulas, table sums and totals round to the currency each row
  resolves through its currency source, and print, CSV and every screen show exactly those places.
  Trusted code uses `currency_decimals(code)`, `round_money(value, code)` (half up) and
  `currency_unit(code)` instead of hard-coding 2. An app with its own currency list writes it to the
  framework with `set_currency_decimals(app, {...})`. Money kept in `Decimal(scale=4)` moves to
  `Currency` with `AlterField`, exactly. Lowering a code's places is refused (409) while stored
  amounts would lose digits; `round_stored_money(app, code, places, actor=...)` is the explicit step
  that rounds them. `/api/schema` sends `currency_decimals`. When a saved record was calculated with
  older formulas, the browser asks for a recalculation instead of saying someone else changed it.
  The Playground adds a KWD customer and a 5-place unit
  ([docs/model-engine.md](docs/model-engine.md#decimal-places-per-currency)).
- **Currency display per site.** Controls, Currencies sets how each code is shown: a text symbol
  (`$`, `€`, `د.إ`) or a small PNG or WebP image (at most 32 KB and 128 x 128 pixels, SVG refused),
  before or after the amount, with or without a space. It applies to forms, lists, boards, totals,
  measures, reports and print designs. Only admins change it, and every change is audited.
  `/api/schema` sends `currency_display`, and trusted code can use `set_currency_display(app, {...})`.
  Report CSV names a currency column's code in its header, `Total (AED)`
  ([docs/controls.md](docs/controls.md#currencies)).
- **The compact record page.** `Main(fields, *tables)` as the first block of `Meta.layout` is the
  primary area, with no heading; every block after it is "more information", shown as rows with a
  one-line summary while closed. `Meta.cards` names up to five derived values (fields with
  `compute=`, `fetch=` or `query=`, and per-record measures) drawn as number cards above the record.
  `Section(..., description=...)` adds a line under a section's title. The side column holds
  Attachments, Activity and Record info. All of it is checked when the registry is built, and
  `/api/schema` sends `cards` (cut per role) and `description`
  ([docs/ui.md](docs/ui.md#compact-record-page)).
- **Record layout blocks.** Besides `Main` and `Section`, `Meta.layout` takes `Table` field names,
  `Related(model, link=None, filters=..., fields=..., limit=..., order=..., label=...)` lists of
  related records, `Html(...)` text with `{field}` values, and `Chart('stat' | 'bar' | 'line', ...)`
  blocks over a related model's declared measures. Filters use the list syntax, and `Ref('field')`
  compares with a field of the record. Related rows and charts come from the list and aggregate
  routes, so row scopes and field permissions apply. Html keeps to the rich text allowlist and
  inserts record values as text only. Controls, Export as code writes the full `Meta.layout`
  ([docs/ui.md](docs/ui.md#record-layouts)).
- **Child table tools, row editor and section rows.** A record's table has Focus and Columns buttons.
  A row's Edit opens the row editor in focus view: the rows as a list beside one form for the row,
  with previous and next, Delete line, Insert below and Done. `Table(..., sections=True)` lets a
  Table hold section rows, headings such as "Goods" that group the rows below them, each with its own
  sums. Iterating `self.lines` still yields only real rows, so existing app code is unchanged;
  `self.lines.sections()` gives `(label, rows)` pairs. The existing routes create, rename, move and
  delete section rows with the same checks as rows. They are stored in `evlet_sections`, so turning
  them on needs no migration. Print, the Journal and revisions include them
  ([docs/model-engine.md](docs/model-engine.md#section-rows)).
- **Image fields: `Image()` and `Meta.image`.** A field holds an image, such as an item photo, as a
  private attachment of the record: PNG, JPEG, GIF or WebP checked by their bytes (SVG refused), up to
  Controls `files.image_max_kb`. A person who cannot read the field cannot load the image.
  `Meta.image` names the record's avatar, shown left of the title. Add one with
  `AddField(model, name, Image())` ([docs/model-engine.md](docs/model-engine.md#image-fields)).
- **Derived values: `derive()` and `Meta.derives`.** A document builds stored values that formulas
  cannot express, such as rows built from a linked record, or a field on each row of a Table. It runs
  on every write and preview, before calculations. The fields and Tables it sets are refused to
  callers (`DERIVED_FIELD_WRITE`, 422) and marked `read_only` in `/api/schema`. `validate()` stays for
  checks only ([docs/model-engine.md](docs/model-engine.md#derived-values)).
- **Closing checks: `before_close(self, to)`.** One read-only hook that runs before a move into a
  final state, a void, a cancel and a delete, on every surface, and refuses with a `ValidationError`
  before anything is written
  ([docs/states-actions.md](docs/states-actions.md#before-a-record-closes)).
- **Cancelled states: `State(..., cancelled=...)`.** Names the final states that mean a record was
  called off. On a voidable State, `"void"` counts without being listed. Lists and boards strike
  cancelled records through, and the record shows when, who and why. Locked or final states show a
  lock, and the starting state a Draft pill
  ([docs/states-actions.md](docs/states-actions.md#cancelled-states)).
- **`self.context.session` in run methods and actions.** A Move's `run` method and an `@action`
  handler can write other rows, such as ledger rows, in their own transaction, with `tx.lock`,
  `tx.insert_many`, `tx.reserve_ids` and `tx.aggregate`. Everything commits or rolls back together.
  It is open only while the handler runs; every other context refuses it with `AccessError` (403)
  ([docs/states-actions.md](docs/states-actions.md#the-transaction-session-in-run-methods-and-actions)).
- **Ledger models.** `Meta.ledger = True` stores a model lean: a database-assigned integer id and the
  declared columns only, with no public surface. Options are `append_only`, `journal`, `timestamps`,
  `indexes` and `period`. An append-only table refuses `UPDATE` and `DELETE` with `ConflictError` on
  SQLite and PostgreSQL. `tx.insert_many(model, rows)` inserts rows with one prepared statement, and
  `tx.reserve_ids(model, count)` reserves ids so rows of one batch can link to each other. New
  migration `SetAppendOnly`, and `evlet ledger list --instance NAME`
  ([docs/ledger.md](docs/ledger.md)).
- **Fixed ids.** Only Evlet makes record ids, and ids never change. Every model table gets a database
  trigger that refuses an id change (framework step `0006_fixed_ids`). `evlet ids check INSTANCE`
  reports rows with an empty, zero or negative id and tables without the trigger; it never rewrites
  ids ([docs/model-engine.md](docs/model-engine.md#only-evlet-makes-ids)).
- **Composite and unique indexes on every model.** `Meta.indexes`, such as
  `[(("station", "on_date", "kind"), {"unique": True}), ("on_date",)]`. A write that breaks a unique
  entry raises `ValidationError` (HTTP 422). `AddIndex(table, ("a", "b"), unique=True)` adds one
  ([docs/model-engine.md](docs/model-engine.md#composite-and-unique-indexes)).
- **Transaction locks.** `tx.lock(*keys, timeout=None)` holds named locks on business keys until the
  transaction ends. A wait past `timeout` raises the new `LockTimeout`.
- **`tx.aggregate(...)`, paged aggregates and long `in` lists.** The transaction session runs the same
  aggregates as `database.aggregate` and sees its own writes. Both take `limit` and `after` to walk
  any number of groups a page at a time. Trusted session queries take `in` and `nin` lists of up to
  30,000 values. HTTP, `Context`, Eva, tools, MCP and the connector keep their limits
  ([docs/measures.md](docs/measures.md#paging-through-many-groups)).
- **Progress for long jobs.** A job handler reports `context.progress(done, total, message)`.
  `Task(..., resumable=True)` runs a long job in steps, each in its own transaction, and resumes from
  the last committed checkpoint. Controls, Jobs and `GET /api/_jobs/<id>` show progress, and
  `evlet jobs list --instance NAME` prints it
  ([docs/jobs-realtime.md](docs/jobs-realtime.md#progress-and-long-jobs)).
- **Workspaces.** `Workspace`, `NavGroup` and `Shortcut` declare named sidebars of models and
  shortcuts to a filtered list or board, a report, a slip or an address, in an app's `workspaces.py`
  or through `Application(workspaces=...)`. `/api/schema` has `workspaces`, with only the items each
  role can open. Admins, and roles with the new Controls access "Customize workspaces", can reorder,
  hide, rename and add items and workspaces per site; overrides never widen access.
  `GET /api/_settings/me` reports `customize_workspaces`
  ([docs/ui.md](docs/ui.md#workspaces), [docs/controls.md](docs/controls.md#workspaces)).
- **List tabs.** `Meta.list_tabs` names the State, Select or Link field whose values are the list's
  tabs, and `Meta.list_tab` the tab it opens on. `list_tabs = None` turns them off. Counts come from
  `GET /api/{model}/list_tabs`, under the list's filters and row scope. Controls sets both per
  instance ([docs/ui.md](docs/ui.md#list-tabs)).
- **`evlet setup` in one go.** `evlet setup myproject --app notes,crm --instance acme --dev` creates
  the project, apps and instance, installs the apps and starts `evlet dev`. `--get` fetches apps
  from Git, `--trust` answers the trust questions, and `--host erp.example.com` prepares a server
  install with a Caddy site and a systemd unit under `deploy/` (`--apply` runs the steps). Running the
  same command again skips finished steps ([docs/cli.md](docs/cli.md#setup-in-one-go)).
- **Smaller model options.** `Integer(grouping=False)` shows a number without thousands separators.
  `Naming(..., label="Project number")` labels the standard `name` field. `Meta.focus` (and `focus`
  on a `Slip`) names the field a new form starts in. `Meta.duplicate = False` hides Duplicate, and
  `copy=False` on a field or `Table` keeps it out of a duplicate. `Meta.summary = False` leaves out
  the summary strip, `Meta.side_blocks` keeps attachments (`files`) or the automatic Related row (`related`), and `Meta.panel_summary = False`
  leaves the cards out of a list's side panel. Measures take `trend=` and `color=`. Reports say
  `source_kind`. All are checked when the registry is built.
- **Choose what a list's side panel shows.** `panel=False` on a field, `Section` or `Table` keeps it
  on the full page only, and `Meta.panel` names the only parts the panel keeps, in order. Controls,
  Form layout sets the same per instance. It is display only
  ([docs/ui.md](docs/ui.md#what-a-side-panel-shows)).
- **In the browser:** saved filters on lists, removing a file from a record, More > Copy record ID,
  Change password from the account menu, a history button for recent records, a notification
  centre behind the bell, and a link from Controls back to the app.

### Changed

- **Controls, Export as code writes code that works.** It writes `Meta` options on the model's class
  (`layout`, `list_fields`, `open_in`, `list_tabs`, `list_tab`) instead of `FormView` and `ListView`
  code the browser ignored.
- **Sign-in lands on the first list, not Docs.** After sign-in, and at any address that matches no
  route, the app opens the start page saved in Settings, else the first list the role can open.
- **Aggregate filters on row-scoped Links.** `GET /api/{model}/aggregate` allows an `eq` or `in`
  filter on a Link to a row-scoped model when every id is a record the caller can read
  ([docs/measures.md](docs/measures.md#permissions)).
- **`Related` and `Chart` take more arguments.** Existing calls are unchanged.
- **The record page shows each fact once.** Key fields show in the header, and the summary strip
  holds only calculated values and measures the header does not show. Record info no longer shows
  the record id.
- **Related records load when shown, five at a time,** with a small pager and View all.
- **Lists run flush to the main area,** and the filter panel docks beside the table as a side
  panel.
- **Controls Jobs lists the jobs on the left** and shows the chosen job's schedules and runs on the
  right. Only the Controls nav list scrolls.
- **Focus rings.** The note composer shows one focus ring, matching rich text fields.

### Fixed

- **Field read checks on chained formulas** walked every path again for each formula that read
  another one, so a dozen chained formulas made requests hang. Each answer is now kept per role and
  model.
- **Percent in string formulas.** `compute="price * discount / 100"` with a `Percent` field failed
  at registration. Percent is now a number there
  ([docs/amendment-v2.md](docs/amendment-v2.md)).
- **Virtual values in record responses.** `stored=False` results were missing from
  `GET /api/{model}/{id}`, the create and update responses and `/lines/` pages, so the browser showed
  "Not set". They are now calculated from the saved values, under the same field read checks.
- **Field locks on create.** `locked_when` was judged against the values being created. A new record
  and a new row have nothing locked now; the lock applies from the next write
  ([docs/finite-calculations.md](docs/finite-calculations.md#field-rules)).
- **Money measures in the right currency.** A sum of a Currency field whose currency comes from the
  record was shown in the default currency. The measures and aggregate routes now return
  `currencies`, and the summaries and charts use it
  ([docs/measures.md](docs/measures.md#currencies)).
- **Hourly image purge.** The `evlet_image_purge` task failed on every run. Held images and
  unreferenced private files are now cleaned up hourly.
- **Rich text images in documents.** Saving a document now links the held images its rich text uses
  and deletes the ones it no longer uses. Before, new images were purged after a day.
- **Records with text ids.** Record pages such as `/app/<model>/01hff1w8vgqwf` are served with 200
  instead of 404, and their move and action buttons show again
  ([docs/routing.md](docs/routing.md)).
- **A read-only child table stays read only in the row editor** on a locked or cancelled record, or
  without write access.
- More > Reset layout puts collapsible sections back to their starting state at once.

## 0.3.0 (05-11-2026)

This release adds rich text with images and mentions, unsaved changes that survive leaving a
record, record names, titles and times, period locks, `Meta.api`, reports and print designs, and
framework migrations through `evlet migrate`. It covers #66 to #118. Evlet is still not
production ready. The calendar engine, notifications and approval workflows are planned for 0.4.0.

### Upgrade notes

- **Run `evlet migrate` for each instance.** An instance migrated with 0.2.0 refuses to serve
  until you do. It backs up the database, then runs the framework migrations in order:
  `0001_startup_tables`, `0002_tool_calls`, `0003_record_names`, `0004_record_times` and
  `0005_unsaved_changes`. Stop the server first. Migrations never run from the browser
  ([docs/app-upgrades.md](docs/app-upgrades.md#upgrade-evlet)).
- **Apps must allow Evlet 0.3.** Change an app's dependency from `evlet>=0.2.0,<0.3` to
  `evlet>=0.3.0,<0.4`. New apps get this by default.
- **Record ids are text outside the database.** Clients read ids as 13-character strings and
  build URLs from them; a decimal id in an API path is now a 404. Existing rows keep their ids.
- **Every record has `name` and `title`.** An app model that declares its own `name` field is
  refused; rename it in an app migration before `evlet migrate` (see Changed).
- **`State` now shows as a badge by default.** A record's state is a coloured badge in the
  header, with its moves as buttons. Add `show="bar"` to a State that is a real pipeline (draft,
  submitted, approved) to keep the stage bar, or `show="none"` to hide it.
- **`Meta.api`.** Nothing changes for existing models (`"full"` is the default). Use `"read"` for
  a model that only trusted Python may write, such as a ledger, and `None` for a model callers
  must not reach. A Link from a reachable model to an `api = None` model must be `hidden=True`.
- **Period locks.** Opt in with `Meta.period = "<date field>"`. Once an admin sets a lock date
  in Controls, Periods, records dated on or before it refuse every write, from HTTP and trusted
  Python alike. Data migrations and repairs that must write there use
  `session.unlocked_periods(reason)`, which is logged and audited.
- **`evlet dev` creates the first admin.** On an instance with no accounts it creates an active
  admin with a random password and prints a one-time sign-in link. Pass `--no-link` to skip it.
  `evlet serve`, tenants and deployments never create accounts. Use
  `evlet users set-password <instance> <username>` to set a real password.
- **Rich text is sanitised on the server.** Every `RichText` write keeps only the allowed tags
  and attributes; scripts, event handlers, `style`, `id`, other classes and `javascript:` or `data:`
  URLs are removed, and links keep only `http`, `https` and `mailto`. `max_length` (20,000 by
  default) counts the plain text. Code that writes HTML from Python gets the sanitised form back.
- **Unsaved changes have limits.** Edits left on a saved record are kept on the server for 30
  days, 200 entries per person, and 256 KB per entry; unsaved new records stay in the browser
  for 7 days, 20 per person. A larger entry stays only in the open tab. Admins change these in
  Controls (`unsaved.*`). Set `Meta.autosave = False` on a model that should keep the leave
  prompt instead.
- **Smaller changes that can break a client or an app.** A report filter field named `group`,
  `model`, `sortable`, `chart`, `export` or `group_by` must be renamed. Link filter errors have
  new text (still a 422 field error). In `/api/schema` a Currency field's code field moved from
  `currency` to `currency_source`. Filters take only the operators of their field kind, up to 50
  conditions, and filtering on a field the role cannot read is a 403.

### Added


- **`Meta.status` and `Select(colors=...)`.** `Meta.status = "<field>"` names a visible Select or
  State shown as the record's status badge and as a badge in lists, for a status the system sets
  (never a button). `colors` maps choices to `blue`, `green`, `amber`, `rose`, `violet`, `teal` or
  `slate`. A legacy string formula may now calculate a Select. The schema adds `status` on the model
  (for roles that can read the field) and `colors` on the field. The Playground invoice shows a
  calculated payment status (Unpaid, Partly paid, Paid) from a new `amount_paid` field; migration
  `0012_invoice_payment_status` adds both columns. Because the invoice now has a calculated field,
  an update to a Playground invoice sends `If-Match` with its ETag, as every calculated document does.
  Badge colours are display only: changing `colors` needs no migration.
- **Unsaved changes are kept when you leave a record, and the record is never written.** Leaving
  a saved record with unsaved edits keeps the edited fields in the new framework table
  `evlet_unsaved` (framework migration `0005_unsaved_changes`, so run `evlet migrate`), and the
  next visit offers Restore or Discard, with a per-field choice when the record changed in the
  meantime. Unsaved new records stay in the browser. Only Save writes the record, so no validator,
  event, number or history runs on leave. New routes `GET /api/_unsaved` and
  `GET/PUT/DELETE /api/_unsaved/<model>/<id>` (signed-in sessions only, own entries only), and
  Controls `GET /api/_controls/unsaved` and `POST /api/_controls/unsaved/clear` (counts only).
  New instance settings `unsaved.server_days`, `unsaved.server_entries`, `unsaved.browser_days`,
  `unsaved.browser_entries` and `unsaved.entry_kb`, the framework schedule `evlet_unsaved_purge`,
  the personal setting `keep_unsaved`, and `Meta.autosave` (`True` by default; `False` keeps the
  leave prompt), which `/api/schema` shows as `autosave`. What to change: nothing, unless a model
  should keep the leave prompt; then set `Meta.autosave = False`. Database tools that list
  framework tables see one more ([docs/ui.md](docs/ui.md#unsaved-changes)).
- **Mentions in the activity composer, and a Mentions inbox.** Notes on a record are written with
  the rich text editor; `@` opens a picker of active people, warning when someone can't open the
  record. Journal `note` and `message` entries take `html` (sanitised, mentions kept) beside `text`.
  Mentioned people get a row in the new per-user inbox (`evlet_inbox`, `/api/_inbox`), shown under
  the bell in the top bar with a live unread count, and an email when their notification preferences
  ask for one. Someone who can't open the record learns only that they were mentioned
  ([docs/journal.md](docs/journal.md#mentions)).
- **Images in rich text.** Paste, drop or upload a PNG, JPEG, GIF or WebP image straight into a
  `RichText` field; SVG is refused. The browser shrinks it to 2,000 px and re-encodes it before
  upload. Images are private attachments of the record, stored in the HTML by id only and served
  through the record's permission-checked download route; an unsaved record's images are held for
  the person for a day and linked on save, and removing an image from the text deletes it on save.
  New Controls settings `files.image_max_kb` and `files.images_per_record` set their limits apart
  from file attachments. Print Design embeds them and record emails send them inline
  ([docs/business-capabilities.md](docs/business-capabilities.md#images-in-rich-text)).
- **`RichText` fields and Evlet's own rich text editor.** `RichText(max_length=20000)` stores
  formatted text as an HTML subset: paragraphs, headings 2 and 3, bulleted, numbered and check lists
  nested up to three levels, quotes, code blocks, dividers, bold, italic, underline, strike, inline
  code, line breaks and http, https and mailto links. The server sanitises every write with a
  standard-library allowlist parser (`evlet/richtext.py`) and stores the plain text beside it in
  `<name>_text` for search, filters (`contains`, `icontains`, `nicontains`, `isnull`) and list cells.
  The browser edits it in a new editor with no dependencies (`frontend/src/evlet/richtext/`):
  `beforeinput` handling, IME and phone keyboards, its own undo, Markdown-style shortcuts, cleaned
  paste from Word, Outlook, Google Docs and web pages, a keyboard-reachable toolbar, a floating
  selection toolbar and a phone toolbar above the keyboard. Print Design prints it formatted. The
  Playground's projects gain a Brief (migration `0011_project_brief`). Nothing to change for
  existing models ([docs/model-engine.md](docs/model-engine.md),
  [docs/ui-framework.md](docs/ui-framework.md#rich-text)).
- **Field order, record tabs and Enter to move on.** `Section(..., flow="columns")` lists a
  section's fields down the left column, then the right (full-width fields break the run); the DOM
  and Tab follow the same order. `Meta.tabs` and `Meta.default_tab` order the record page's tabs and
  choose the one it opens on, validated at registration. The schema adds `flow` per layout entry and
  `tabs` and `default_tab` per model (additive). The Controls form layout gets Fields go, drag to
  reorder fields and sections (mouse, touch and keyboard, with announcements) and a Record tabs card;
  a layout with a tab order is saved as `{"sections", "tabs", "default_tab"}`, and plain lists load as
  before. Tab skips read-only and calculated values. A new Appearance setting, "Enter moves to the
  next field" (`enter_next`, off by default), speeds up data entry. The Playground's Customer uses
  `flow="columns"` and Project sets `Meta.tabs`.
- **Collapsible form sections.** `evlet.Section(title, fields, *, collapsible=True, collapsed=False)`
  in `Model.Meta.layout` is a section people can open and close; `collapsed` is `False` (open),
  `True` (closed) or `'empty'` (closed when every field is empty on an existing record). Plain
  `('Title', fields)` groups still work and always show. Each UI schema layout entry gains
  `collapsible` and `collapsed` (additive). The Controls form layout gets Can collapse and Starts
  per section, stored as optional `collapsible` and `collapsed`; older saved layouts load as before.
  Record pages remember each person's choice per model, with Reset layout in the More menu; on phones
  sections after the first start closed. Migration checksums do not change. The Playground's Project
  shows all three starting states, so its Planning group is split into Planning and Schedule
  ([docs/business-capabilities.md](docs/business-capabilities.md#collapsible-sections)).
- **Created and last modified on every record.** Every model table gains four framework columns,
  `evlet_created_at`, `evlet_created_by`, `evlet_modified_at` and `evlet_modified_by` (UTC times and
  user ids), filled in the same statement as every write: the record routes, the document pipeline,
  actions, moves, effects, void, unpost, repost and revise, `business.context(user)` and raw sessions
  (as the engine, or `session.actor`). Record details carry them as `_audit`, outside the ETag, with
  who as `{"id", "name"}` (null for the engine and for portal roles). The record page's Record info
  shows "Created 2 hours ago · Aslam" and "Last modified", with the exact time on hover and a click to
  switch to exact times, remembered per person; the Activity tab's times are relative too. A new
  browser component, `RelativeTime`, shares one minute clock that pauses in a hidden tab
  ([docs/model-engine.md](docs/model-engine.md#record-times), [docs/ui-framework.md](docs/ui-framework.md#relative-times)).
  What to change: run `evlet migrate`; framework migration `0004_record_times` adds the columns and
  fills them from the Journal, or from the time in the record id. A model may not declare a field with
  one of these names. Fixture scripts that need stable output wrap generation in
  `evlet.audit.fixed_times()`, as they do with `sequential_ids()`.
- **Period locks.** `Meta.period = "posting_date"` (and optionally `Meta.period_scope`) dates a
  model; admins set lock dates in Controls, Periods, with an audit trail. Records dated on or before
  a lock refuse every create, change, delete, move, correction and effect row, from HTTP and trusted
  Python alike, with `{"posting_date": "This date is in a closed period (locked up to 31-03-2026)"}`.
  `Session.unlocked_periods(reason)` and `Context.unlocked_periods(reason)` open them for a migration
  or repair, logged and audited. Mirror rows of a void or unpost in a closed period move to the first
  open date ([docs/model-engine.md](docs/model-engine.md#closed-periods),
  [docs/effects.md](docs/effects.md#closed-periods)). The Playground's ledger entries
  (`LedgerEntry`, `api = "read"`, written by Post to ledger, totalled by the Ledger balances report) and invoices show both; migration
  `0009_ledger` adds the table.
- **`Meta.api` sets how much HTTP surface a model gets.** `"full"` is the default and changes
  nothing. `"read"` lets callers (HTTP, MCP, Eva, the connector) read the model but write it in no
  way, for any role and whatever Controls overrides say; only trusted Python (sessions, actions,
  moves, services, jobs) writes it, so a posting function can be the only way into a ledger.
  `None` gives the model no surface: its routes answer 404 and it is left out of the schema,
  Discovery, Controls and the tool lists. A Link from a model callers reach to an `api = None`
  model must be `hidden=True` ([docs/model-engine.md](docs/model-engine.md#how-much-of-a-model-callers-reach)).
  A Python report may read an `api = None` model; its own `roles` decide who sees what it returns
  ([docs/reports.md](docs/reports.md#models-callers-cannot-reach)).
  Nothing to change for existing models. The schema adds `"api": "read"` on read-only models.
- **`evlet dev` creates the first admin.** On an instance with no accounts, `evlet dev` creates an
  active admin (`admin`, or `--user NAME`) with a random password that is never shown and prints a
  one-time sign-in link, so you type no password or two-step code in development. `--no-link` skips
  both. `evlet serve`, tenants and deployments never create accounts. New
  `evlet users set-password <instance> <username>` sets a real password from the server shell. It
  asks twice, enforces `security.password_min`, ends the user's sessions and is audited as `cli`
  ([docs/cli.md](docs/cli.md#development-sign-in-links)).
- **Report view.** Reports show in the browser at `/reports/<name>`, listed in the sidebar and
  at `/reports`: the filter bar, typed rows, totals, an optional chart, Export (CSV) and Print.
  New, all optional: `Report.group`, `model`, `sortable`, `chart` (`evlet.Chart`, a new root
  export) and `export`; `Column(source=...)` hides a column from people who cannot read that field;
  `run()` may return `totals` for every row and reads the sort as `context.sort`. New route
  `POST /api/_reports/<name>/export.csv`. The evaluate route adds `rules`. Existing reports need no
  change; a report with a filter field named `group`, `model`, `sortable`, `chart` or `export` must
  rename it ([docs/reports.md](docs/reports.md)).
- **Report groups and saved views.** `Report.group_by` keeps each group's rows together with a
  heading and a subtotal; `run()` may return `groups` with each group's count and totals for every
  row, and `context.sort` starts with the group column. People can save a report's filters and sort
  as named views. `DataTable` gains `rowClass`. A filter field named `group_by` must be renamed.
- **Print designs.** `PrintDesign` (a new root export) prints a record or a report to PDF through
  WeasyPrint: blocks in a header, main, footnote, footer and watermark region, Jinja templates in a
  sandbox with every value escaped, HTML for any single block, page number formats, and a footnote
  snapped to the bottom of the last page. `Application(prints=[...])` registers designs. Printing is
  the new `print` operation (admin by default; other roles when their Rule names it). It needs the
  optional extra `evlet[print]`; without it the print routes answer 503
  ([docs/printing.md](docs/printing.md)). Record views get a Print button with a PDF preview, and
  Controls gets a block designer for stored designs. These are additions; existing apps need no change.
- **API stability for apps.** [docs/api-stability.md](docs/api-stability.md) names the
  surface apps can rely on (the root exports, field keywords, lifecycle decorators and the
  `evlet.ui` names in the app docs), the deprecation rule and what stays internal.
  `tests/test_public_api.py` pins those names and signatures. A change needs a regenerated
  snapshot and an entry here.
- **Tool Engine and Eva exports.** The root exports gain `AI` (Eva's model settings),
  `Application(ai=...)` turns Eva on for an application, and `@api(..., tool=True)` offers an
  app service as a tool to Eva and MCP clients ([docs/eva.md](docs/eva.md),
  [docs/tools.md](docs/tools.md)). These are additions; existing apps need no change.
- **`DevSignIn` export.** The root exports gain `DevSignIn`, which serves the one-time
  development sign-in links of `evlet dev` and `evlet playground` ([docs/cli.md](docs/cli.md#development-sign-in-links)).
  Never wrap an application you serve with it.
- **Evlet upgrades go through `evlet migrate`.** `apps.lock` and the installed manifest
  now record the Evlet version and its last framework migration. An instance migrated
  with another Evlet version refuses to serve and asks for `evlet migrate`, which backs
  up the database and runs ordered, checksummed framework migrations
  (`evlet_framework_migrations`) on the staged copy. Existing instances need one
  `evlet migrate` after upgrading; it adopts today's startup tables with no other change
  ([docs/app-upgrades.md](docs/app-upgrades.md#upgrade-evlet)).
- **Field retirement, safe type changes and data steps.** `RetireField` removes a field from the
  models and API while keeping its column and values; `DropField` deletes a retired field's column
  only with `allow_destructive=True` (`evlet migrate --allow-destructive`, which keeps a backup).
  `AlterField` converts Integer to Decimal, widens a decimal scale, lengthens text and adds Select
  choices, validating every stored row in the migration transaction. `RunData(function)` runs a
  trusted data step right after its own migration; `RunData(..., maintenance=True)` may write
  confirmed and posted records only with `--allow-maintenance`, and each such step is audited. A
  retired Link drops its foreign key. `--plan` suggests RetireField and AlterField
  ([docs/model-engine.md](docs/model-engine.md#retiring-and-dropping-fields)).
  `RetireField`, `DropField`, `AlterField` and `RunData` are new root exports.
- **Migration plans.** `evlet migrate <instance> --plan` and `database.plan(migrations)` show the
  pending migrations and each model, field and property that differs from the models, with a
  suggested migration; nothing is written. `evlet makemigration <app> --instance <instance>`
  writes that suggestion into a flat app. A mismatch error now lists the same differences.
  `AddTable(parent, name, ChildClass)` adds a child table without hand-written owner and position
  fields, and `CreateModel` no longer compares the Python class name ([docs/model-engine.md](docs/model-engine.md#planning-a-migration)).
  `AddTable` and `MigrationPlan` (what `database.plan()` returns) are new root exports.
- **Team and hierarchy row scopes.** New root exports `Hierarchy` and `any_of`. `Hierarchy(model, parent=...)` declares a reporting tree, and
  `Hierarchy.team(field)` is a row scope over the user's linked record and everyone below it at any
  depth, resolved in SQL with a recursive query on SQLite and PostgreSQL. `any_of(...)` combines
  row scopes and filter objects with OR. They apply on every surface a row scope covers
  ([docs/business-capabilities.md](docs/business-capabilities.md#team-and-hierarchy-scopes)). List pages
  now check Link values for the whole page at once instead of per row.
- **Light and dark themes.** Every screen of the browser UI comes in light and dark, or
  follows the device (`theme` in Settings, Appearance: `"light"`, `"dark"` or `"system"`, now
  the default). The server writes the theme on `<html>` before the page paints, so nothing
  flashes, and the sign-in page keeps the browser's last theme. The sidebar, account menu,
  palette and Docs switch it. The config block gains `"theme"`. Components use colour tokens
  only, and a test checks WCAG AA contrast of the token pairs in both themes
  ([docs/ui-framework.md](docs/ui-framework.md#themes)).
- **List filters like Frappe's.** The Filter button opens rows of field, condition and value,
  any number of them, combined with AND. The field picker searches hundreds of fields and each
  child table's fields; conditions follow the field type (like, in, between, timespan and more);
  values use the form's own pickers; active filters show as chips and stay in the address
  ([docs/ui.md](docs/ui.md#filters)). Links in the old `?f={"field": value}` form still open.
- **Filter lists and child table filters.** `filters` also takes a list of `[field, operator, value]`
  conditions and child groups `{"child": "prices", "match": "any" | "none", "where": [...]}`,
  compiled to `EXISTS` / `NOT EXISTS`, in Python queries and the list, aggregate and measures
  routes ([docs/model-engine.md](docs/model-engine.md#filter-lists-and-child-tables)). New
  operators: `between`, `nin`, `nicontains`. Each field kind now takes only its own operators
  (a `gt` on a Boolean or `icontains` on a number is a 422), and the schema sends them as each
  field's `operators`; child tables in the schema say whether they are `filterable`. A query
  takes up to 50 conditions (was 20 filters). Filtering on a field or child table the role
  cannot read is a 403, the same as an unknown one.
- **Pickers.** Select fields, and every select on the Settings and Controls pages, open Evlet's own list (current choice ticked, search for long
  lists, Clear for optional fields) instead of the browser's menu. Date, date-time, time and
  duration fields keep their typed input and add a calendar or steppers. List pages filter
  date fields by range, with presets.
- **Typed dates and times** are read the forgiving way: `120627`, `1/6/27`, `1206`, `today`,
  `+3`, `935`, `12.35pm`, `9am`, `120627 1235`, `90m`, in the day, month and year order of the
  person's date format. Impossible dates are refused, never guessed ([docs/ui-framework.md](docs/ui-framework.md#typing-dates-and-times)).
- **Durations** also take `1.30` and `1:30:20` (hours, minutes, seconds), decimal units such as
  `1.5h` or `1.5m`, and words such as `1 hr 30 mins`. A dot without a unit needs two minute digits,
  so `1.5` is refused.
- **Playground items.** A new Item model has about 200 fields and two child tables (prices,
  barcodes), to try filters at scale. Run `.venv/bin/python -m examples.playground.migrate` (migration `0005_items`) on an
  existing Playground database.
- **Playground invoice numbers.** New Playground invoices are named by a naming series,
  `INV-{YYYY}-{#####}` dated by the posting date (`INV-2026-00001`), in a new `number` field
  (migration `0006_invoice_number`; run `python -m examples.playground.migrate`). `reference` is now
  labelled Customer reference. `/api/schema` marks a naming series field with `naming: {"field": ...}`
  and the placeholder `Assigned on save`, and the New screen shows that field read only
  ([docs/sequences.md](docs/sequences.md#naming-series)).

### Changed


- **Changed default: a State shows as a header badge, not a stage bar.** `State(..., show=...)`
  takes `"badge"` (the new default: a coloured status badge in the record header, with the moves
  as header buttons), `"bar"` (the stage bar, as before, for pipelines such as draft, submitted,
  approved) or `"none"`. What to change: add `show="bar"` to a State that is a real pipeline
  to keep the bar. The schema's `state` entry adds `show`. The badge and the bar now offer only
  the moves this person may take now; states only the system reaches, and moves for other roles or
  whose condition is not met, are plain text. `_moves` now also blocks every move on a
  `Meta.api = "read"` model (`You cannot change this record`) and on a record in a closed period
  (`This record is in a closed period`). The testCRM deal and the amendment quote declare
  `show="bar"` ([docs/states-actions.md](docs/states-actions.md#how-a-state-and-a-status-show)).
- **Breaking: record ids are text.** New records get a 63-bit, time-ordered id (milliseconds since
  01-01-2026 and 21 random bits), stored as before in the `INTEGER` primary key. Outside the
  database an id is always 13 lowercase Crockford base32 characters, such as `01hc1sd9vc1ye`: JSON
  bodies, Link values, `{"model", "id"}` References, row ids, the journal, events, Slips' `source`,
  Eva and MCP tool arguments, and URLs (`/api/invoice/01hc1sd9vc1ye`, `/app/invoice/01hc1sd9vc1ye`).
  Ids are never JSON numbers, because a browser cannot hold 63 bits in a number. Existing rows keep
  their ids (42 shows as `000000000001a`); nothing is rewritten.
  What to change: clients read ids as strings and build URLs from them. A decimal id in an API path
  is now a 404 (the browser turns an old `/app/invoice/42` bookmark into the text id). Writes still
  take a JSON integer for a Link or a row id. In Python, `record.id` and Link values are
  `RecordId` (a new root export), an `int` whose `str()` is the text id; `Database.get` takes either
  form, and services and actions may take `RecordId` arguments
  ([docs/model-engine.md](docs/model-engine.md#record-ids)).
- **Breaking: every record has a standard name and title.** Record models (not Table rows) gain
  two framework columns next to `id`. `name` is the human identifier, unique per model, filled by
  `Meta.naming`: a naming series (which now fills `name` by default), the model's
  `autoname(self, context)` method (`Naming()`), or people typing it (`Naming(manual=True)`), on
  create, on confirm (`assign_on="confirm"`, gap-free numbers for confirmable documents) or on
  entering a state. Once assigned, people who may write the field can change it with a normal
  edit; Links point to the id, so nothing else changes. `title` is the display text Link pickers,
  lists, search and Eva show: a declared `title` field, or kept in sync from `Meta.title_field` or a
  `Meta.title = "{first_name} {last_name}"` template, falling back to the name, then the text id.
  Record pages show the title as the heading and the name in mono next to it
  ([docs/model-engine.md](docs/model-engine.md#name-and-title)).
  What to change: an `Application` refuses a model that declares its own `name` field; rename it in
  an app migration, such as `RenameField('customer', 'name', 'customer_name')`, and point
  `Meta.title_field` at it (or rename it to `title`). Then run `evlet migrate`: framework migration
  `0003_record_names` adds the columns to existing tables and fills every title. API responses and
  the schema now include `name` and `title`; the schema's `title_field` is `title`.
  The Playground's `Customer.name` is now `customer_name`, `Employee.name` is `full_name`, `Project.name` is `title`, and invoice
  numbers moved from `number` into `name` (migration `0008_record_names`).
- **Link filters that read another field follow it in the form.** For a Link such as
  `branch = Link(Branch, filters={"company": Ref("company")})`, the picker now lists only records
  that fit the form's current, unsaved values (before, it ignored `filters`), and asks for an empty
  referenced field first. Changing a field checks every Link whose filters read it, on the same row
  and on Table rows through `Ref("parent.<field>")`: a value that still fits stays, one that no
  longer fits is cleared with a note such as "Cleared because Company changed", and chains clear
  together. The field error is plainer: "Port office is not in Summit Services." with one filter
  and readable titles, "Choose Company first." for an empty referenced field, and otherwise "This
  Branch doesn't fit the other values on this form." It never shows a title the role cannot read.
  What to change: code or tests that match the old text "The selected record does not match the
  current filters" match the new messages; the error stays a field error with status 422. The
  schema sends `behavior.<field>.filters` for models with no other rules too. The Playground's
  Invoice has a Project limited to the customer's projects (migration `0010_invoice_project`)
  ([docs/business-capabilities.md](docs/business-capabilities.md#link-filters), [docs/ui.md](docs/ui.md#link-filters)).
- **Columns menu with drag and a pinned range.** Child tables and reports share one Columns menu:
  drag a grip (mouse, touch, or Space and the arrow keys) to reorder, and drag columns above a
  divider, or use the pin button, to pin any number of them on the left. `TablePrefs` gains an
  optional `pinned` count; prefs saved without it keep the first column pinned. The up and down
  arrow buttons are gone. Its dragging uses the shared `dragList`, as the form layout editor does. A child table's Focus view keeps a compact record header (mark, type,
  title, number, Back to form) above the table and the save bar below it (the `heading` option of `ChildTable`).
- **Where a Currency field's code comes from.** `Currency(currency=...)` also takes
  `"link.field"` (a field of a linked record) and `"settings.app.key"` (an app setting). In
  `/api/schema`, `currency` now only ever holds a code; a field on the record (`"code_field"`)
  is sent as `currency_source: {"field": "code_field"}` instead of `currency: "code_field"`.
  A client that read the field name from `currency` should read `currency_source`.
- **Account links are audited.** `LocalAuth.link_user` and `unlink_user` take an `actor` and write
  each change to the Controls audit log (area Users); `evlet link-user` records `cli`.
- **Form fields** are 40 px tall with a soft focus ring, a 14 px label and a blue required
  mark. `help_text` now shows under the input (an error takes its place). The new
  `tooltip=` field option puts its text behind a ? icon at the end of the input; Controls can
  change it and exports it.
- Integer and Decimal fields show their `suffix` after the value at rest too (`5.00%`).
- **Compact Related block on the record page.** The side panel lists each related model as a
  36px row: icon, name, count and chevron, as real links. Relations with records come first, most
  records first. Those with none fold into one line, "No records: ...", and each name still opens
  the Related tab. Five rows show at first and "Show all" expands the rest; the choice is kept per
  user and model. The count no longer runs into the name.
- **Offline docs show user guides only.** Handoff plans, the model engine ledger,
  milestone notes, the specification and the testCRM notes moved to `docs/internal/`.
  They are no longer in the wheel or shown by `evlet docs`. The contributor guide moved
  to `CONTRIBUTING.md`.
- **Smaller source distribution.** The sdist no longer carries tests, scripts, lock
  files, internal docs or the browser test fixtures. It keeps what building and
  installing Evlet needs, including the browser interface source.
- **Version 0.3.0.** Generated apps and the examples require `evlet>=0.3.0,<0.4`. Apps that
  declare `evlet>=0.2.0,<0.3` must widen the range to install with 0.3.0.

### Fixed

- **Focus in the editable child table.** Clicking a cell focuses it while another cell is
  being edited, with one active cell at a time (a cell that can't be committed keeps the focus,
  and an unchanged cell never blocks). Tab and Shift Tab reach every editable cell from a cell in
  navigation mode too, then go on to Add row. A choice from a dropdown or Link search returns the
  focus to its cell, so Tab and Enter continue as the footer says.
- **Letter avatars and record tiles are centred again.** A record page's meta row styled
  every nested `span`, which turned the avatar and the rounded-square tile there into flex boxes
  with the letter off-centre. The rule now reaches only the row's own items, and `.avatar` and
  `.org-mark` set `line-height:1`.
- The Link field's record mark no longer stretches across the input.
- **Unreadable dates, times and durations keep the field's value** on blur or Enter and say what
  was typed ("Couldn't read 1.62 as a duration"). The API keeps accepting only the stored forms.
- The record state bar no longer stacks vertically: the time picker's spinner had reused its `.stepper` class and now uses `.time-stepper`.

## 0.2.0 (02-11-2026)

This release replaces the browser interface with Evlet's own UI framework, adds the
model engine, and adds Controls and Settings for administrators. It covers #30 to #63.

### Upgrading from 0.1.2

- **Apps must allow Evlet 0.2.** Apps declaring `evlet>=0.1.2,<0.2` refuse to load on
  0.2.0. Change the dependency to `evlet>=0.2.0,<0.3`. New apps get this by default.
- **SolidJS is gone.** The browser interface is Evlet's own UI framework
  (`frontend/src/evlet/`). The Vue harness, the Projects demo and the Python page renderer
  were removed from it. Python pages, native panels, report screens and form dialogs keep
  their Python APIs, routes and tests but are not shown in the browser
  ([docs/ui.md](docs/ui.md#not-rendered-by-this-interface)).
- **Security defaults changed.** Sessions last 12 hours (was 8) and sign-in locks after 5
  failures (was 10). Set `security = Security(session_hours=..., lockout=...)` in an
  instance's `config.py` to choose other starting values. Saved settings looser than the
  new values are clamped.
- **Two-step sign-in is enforced.** People in a role that requires two-step set it up at
  their next sign-in and can't use the app until they do. Admins should sign in right
  after upgrading. `evlet users reset-two-step` resets it from the shell.
- **New core dependency: `cryptography`.** It encrypts connector secrets, mailbox
  sign-ins and two-step secrets (AES-GCM). It installs automatically with Evlet.
- **Proxies must be listed.** `X-Forwarded-For` is only trusted from addresses in
  `Instance(trusted_proxies=...)`. Behind a reverse proxy, add it, or every visitor looks
  like the proxy. Controls warns when it sees forwarded headers from an unlisted proxy.
- **Run `evlet migrate`** for each instance after upgrading. Migrations never run from
  the browser.

### Model engine

- Expressions: automatic rounding to the target field, dates (`today()`, `days()`, date
  arithmetic), Link hops, `when(cond, a, b)`, with a TypeScript mirror in the browser.
- Rules: `initial`, `applies_when`, `required_when`, `locked_when`, `Recompute`
  migrations, and new field types (Phone, Percent, Time, Duration, Tags, Ref).
- Child tables (`Table`) with row limits, paging and batched loading, tested at 1,000 rows.
- States and moves: `State`, `Move`, locked and final states, asked values, `available_when`.
- Corrections: `void`, `revise`, and admin-only `unpost` and `repost` of posted documents.
  Unpost keeps the document number and cancels what was posted with reversing entries. A
  record that has ever posted can't be deleted.
- Effects: posting rows with `Effect`, `Swap` and `Negate`, balance checks and
  `evlet effects check`.
- Sequences: gapless numbering with period resets and scopes.
- Journal: an append-only record history with a hash chain and `journal verify`.
- Measures: totals and counts declared on models, served by one aggregate API.
- Meaning: `key_fields`, `relations`, `Meta.attachments` and `view_for`.
- Posted records are never recalculated by `Recompute` unless an admin runs
  `evlet migrate <instance> --recompute-posted`. Void records are always skipped.

### Browser interface

- Evlet's own UI framework: fine-grained reactivity, no virtual DOM, no runtime
  dependencies.
- A component library, and generated screens for every model: lists, boards, record
  pages, child tables, a command palette, actions and the journal.
- Login, Docs, the account menu and personal settings.
- Fonts are bundled under the OFL. The dark theme is hidden for now.
- testCRM (`examples/testcrm`), a CRM written as `models.py` only, used as the working
  example and end-to-end test.

### Routing and hosts

- A route table with reserved paths, `routes.py` and `evlet routes`.
- Sub-hosts, sign-in realms (desk, portal, public) and their cookies, API scopes, static
  and server frontends, and a customer portal through `evlet_user_links`.
- `evlet proxy` generates reverse-proxy configuration.

### Controls (administrators)

- Users, roles, permission overrides, an append-only audit log and a config version.
- Fields added from Controls (`x_` fields) are visible to every staff role by default.
  Portal roles see them only when an admin grants them.
- Naming series over the gapless sequence counters.
- Apps, routing, jobs and audit pages, and export of overrides as code.
- Opening Controls can be given to a role without making it admin. Only admins grant admin.
- An override that no longer validates denies access and is listed under Needs attention.
- Any change in Controls asks for a two-step code, valid for 10 minutes on that session.

### Settings and security

- Two-step sign-in (TOTP) with backup codes, checked per session.
- Sensitive personal settings ask for a two-step code, or the password when two-step is off.
- Ending access goes through one function. A password change and "Sign out everywhere"
  ask whether to also revoke API keys. A two-step reset, deactivation and break-glass
  always revoke them.

### Connectors and integrations

- Connectors with encrypted secrets, email accounts and personal API keys.
- Remote MCP for AI assistants, with OAuth 2.1 and PKCE.
- Personal mailboxes that link messages to records for models that opt in with
  `Meta.mail`.

### Fixes

- A dropped IMAP connection during sign-in no longer deletes the saved mailbox sign-in.
- The PostgreSQL CI job runs every test file that has PostgreSQL variants.
- Deleting a parent with more than 100 legacy child rows no longer fails.

## 0.1.2

Merged UI and CLI release. See the `archive/release-pypi-0.1.2` tag.
