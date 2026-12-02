# Controls

`/controls` is the locked admin page of an instance. It is the framework frontend
`evlet.controls`, not a generated model. It is built from the Evlet stylesheet and components, with
its own theme so it reads as the control panel of the system (see [Layout and look](#layout-and-look)).

| Group | Sections (address under `/controls`) |
|---|---|
| | Overview (`/controls`), Needs attention (`attention`) |
| People & access | Users (`users`), Roles & permissions (`roles`), Sign-in & security (`security`) |
| Configuration | Settings (`settings`), Overrides (`overrides`), Apps & models: Apps, Models, Naming, Periods, Print designs and Currencies as tabs (`apps`, `models`, `naming`, `periods`, `prints`, `currencies`) |
| Infrastructure | Hosts & routing (`routing`), Sites (`sites`), Proxy & TLS (`proxy`), Jobs (`jobs`), Backups (`backups`) |
| AI & integrations | AI & MCP: Eva, MCP and Usage as tabs (`eva`, `mcp`, `usage`), Connectors & email as tabs (`connectors`, `email`), API keys (`keys`) |
| Audit & logs | Audit log (`audit`), Tool log (`log`) |
| System | System (`system`) |

`/controls/permissions` from earlier releases opens Roles & permissions on the same role
(`?role=`).

Needs attention (its own page; the Overview shows the first five) lists what is wrong now: an app waiting to be migrated or a server that still
runs the old version, overrides that no longer apply (and what fails closed meanwhile), skipped
naming series, connectors and email accounts whose last test failed, screen extensions that no longer fit a form layout, failed jobs, and roles that
must use two-step sign-in but can't because the `cryptography` package is
missing or the secret key file is refused. An application without a secret key (not an instance)
has no two-step sign-in, and nothing is listed for it.

Each item links to the section that fixes it and leaves the list once it is fixed; the rail counts
the items on that section, and the system strip shows the total.

The Overview's Instance card and the System page show the instance's name, primary host, Evlet
version and, for an instance of a project, its **Instance id** and **Project id**
([Project and instance ids](../reference/cli.md#project-and-instance-ids)) and the project's mode, Development or Production
(`project.json`). An application built in Python has an instance id too, made when its database is
first set up. The ids and the mode are in the Controls state only, which signed-out visitors and
sub-hosts never get.

## Layout and look

- **System strip** (graphite, in both themes): the instance name and primary host, a Production or
  Development badge for an instance of a project, the instance and project ids with copy buttons,
  the Evlet version and config version, the Needs attention count (a link to that page), **Jump to**
  (Ctrl or Cmd K: every section and tab, filtered as you type), the light or dark theme (saved as the
  person's Settings preference) and **Back to app**.
- **Section rail** (graphite): the groups above, with counts: active users and saved overrides in
  grey, things to fix in amber. Below 760 px wide it is a menu behind the strip's menu button.
- **Change bar**: drafts of overrides (permissions, settings, models) wait in one change set. Review
  shows each change as a diff, Discard drops them, Save changes (or Ctrl or Cmd S) sends them in one
  request. Leaving the page with drafts asks first.
- **Theme**: token overrides on `<html class="ev-controls">` (`controls/theme.css`): a teal system
  accent, cooler greys, square cards, 36 px table rows and monospace for ids, keys, hosts and
  releases. Dialogs, tables, tabs, buttons and fields are Evlet's own; dialogs keep focus inside and
  close with Escape.
- **Custom parts**: the permissions matrix (models × read, create, update, delete and actions, with
  greyed boxes the app files do not allow, marked cells for unsaved changes and arrow-key
  navigation between boxes), the print designer, the naming tester and the Models field editor.

## Settings, System, Backups and Proxy & TLS

- **Settings** lists every setting Controls can change, with the app files' value and the one in
  use as a diff, its source (Default, App, Override or Draft) and a link to the section that edits
  it. Reset puts the file value in the change bar.
- **System** (read only, `GET /api/_controls/system`) shows the runtime (Python, Evlet, when the
  server started, your address as Controls sees it), the framework migration steps with when and by
  which Evlet each was applied (a waiting step shows `evlet migrate <instance> --plan --trust`), the
  latest backups and the server-shell commands. It never runs them: migrating, backing up and
  restoring change the instance and stay server-shell commands ([CLI](../reference/cli.md)).
- **Backups** (read only) lists the backup sets in `instances/<name>/data/backups` (time, size and
  whether sites or uploaded files are kept with it) and copies each one's `evlet restore` command.
  An application built in Python has no instance folder and says so.
- **Proxy & TLS** (read only) checks each host's DNS and certificate on demand and shows the Caddy or
  nginx config `evlet proxy` would write. Evlet never writes or reloads the proxy from the browser.
- **Sites** lists the instance's sites and releases ([Sites](sites.md)) over the site routes,
  which need **Manage sites**. Publish draft (with a release note) and Roll back ask first; both
  are audited. Without Manage sites the page says how to get it.

## Access

- Served on the primary host only. Sub-hosts get 404 for the page, every
  `/api/_controls/*` route and `/api/auth/users`, from the route table. Without a primary
  host (development, or a tenant whose factory keeps the default route table) every host
  the instance accepts counts as primary, except sub-hosts. So each tenant of a
  `TenantApplication` manages its own users on its own host, in its own database.
- Only desk roles open Controls. Portal roles never do, whatever their settings.
- Every instance has the built-in **System Administrator** (username `admin`, role
  admin), like the Administrator in ERPNext. See [The Administrator](#the-administrator).
- Open to roles with "Opens Controls" on. `admin` always has it; it can't be turned off.
- Opening Controls is not the same as being admin. Only admins can give or remove the admin
  role, change admin accounts (role, active, password, sessions), add admin users, create or
  delete roles, change framework roles and turn "Opens Controls" on or off. Other roles that
  open Controls manage the other users, custom role descriptions, overrides and settings.
- Everyone else gets 404 on the page and on every `/api/_controls/*` route. Anonymous
  visitors to the page go to `/login?next=/controls`.
- `ControlsAccess(allow_ips=...)` in `routes.py` and the `security.controls_ips` setting can
  both narrow it; a request must match both lists when both are set. The address checked is
  `LocalAuth.client_address(scope)`: `X-Forwarded-For` counts only when the connection
  comes from one of the instance's `trusted_proxies` ([Frontends and routing](../concepts/routing.md)). Sign-in
  throttling and the public endpoint limit read the same address. A local or private peer that
  keeps sending forwarded headers without being trusted is listed under Needs attention, each
  peer on its own with its `trusted_proxies=(...)` line, to add only if that address is your
  reverse proxy; the header stays ignored until then.
- `ControlsAccess(require_two_step=True)` opens Controls only to sessions that finished two-step
  sign-in; others get a message that sends them to Settings and back through sign-in. Roles that
  must use two-step sign-in (see [Security](controls-models.md#security-rules)) need such a session too, when the instance can keep secrets: they
  can't use anything until two-step sign-in is set up (see [When the code is asked](two-step-sign-in.md#when-the-code-is-asked)).
- **Changes ask for a fresh code.** For a person with two-step sign-in on, every request that
  changes something in Controls (any `POST`, `PUT`, `PATCH` or `DELETE` under `/api/_controls/`,
  except trying a naming series, and under the older account routes `/api/auth/users`) needs a
  code from the last 10 minutes on this session. Signing
  in with a code counts. Otherwise the answer is 403 `VERIFY_TWO_STEP: ...`; the page shows a code
  dialog, sends the code to `POST /api/_settings/me/two-step/verify` and sends the change again.
  Reading Controls never asks. An admin setting someone else's password is a Controls change.
- **Passwords set by a role that is not admin.** A role that opens Controls can set the password
  of someone who is not an admin, which lets it sign in as them. Admin accounts are refused (403).
  The audit row says it plainly: `Password set by <username> (role <role>), who is not an admin`,
  with the target and the time. An admin, or someone setting their own, gets `Password set`.
- Admins can **Reset two-step** for a user (`PATCH /api/_controls/users/<id>`
  `{"two_step": "reset"}`), and `evlet users reset-two-step <instance> <username>` does the same
  from the server shell. Both are audited and revoke all the user's access, API keys included
  (see [Ending access](#ending-access)); see
  [Set-up at sign-in: trust on first use](two-step-sign-in.md#set-up-at-sign-in-trust-on-first-use) for why it exists.
- Break glass from the server shell:

  ```
  evlet controls grant <instance> <username>
  ```

  It makes the user an active admin, revokes all their access including API keys and writes an
  audit row by `cli`. It keeps the allowed networks set in Controls (`security.controls_ips`).
  When there are some, it says so. On an SSH session it also checks the address you connected
  from: if that address is not in them, you are still locked out, and it tells you to run it again
  with `--clear-allowlist`. Your browser may reach the server from another address than your SSH
  session, so check the list it prints either way.

  ```
  evlet controls grant <instance> <username> --clear-allowlist
  ```

  `--clear-allowlist` also clears the allowed networks set in Controls, with a second audit row.
  Running the command again revokes the user's sessions again. It can't change `routes.py`: when
  `ControlsAccess` there limits the networks, the command says so and you edit `routes.py`.
- Saving allowed networks that leave out your own address asks first.

### The Administrator

Every instance has one account it creates itself: username `admin`, full name
"System Administrator", role admin, marked `builtin` in `evlet_users`. New databases get it at
startup. Older ones get it from the framework step `0008_administrator`, which `evlet migrate`
runs; if another account already uses the username `admin`, the step stops with a
message and changes nothing, so rename that account first.

- It starts with **no password**, so nobody can sign in as it until one is set: through the
  development sign-in link and the "Set your password" screen ([Development sign-in links](../reference/cli.md#development-sign-in-links)),
  with `evlet users set-password <instance> admin`, by an admin in Controls, or on first-run
  setup in the browser by choosing `admin` as the username.
- Its username, full name and role never change, and it can't be deactivated or deleted. Every
  route refuses with 409 "The Administrator account is built in...": Controls Users, the older
  `/api/auth/users` routes and the profile (`/api/_settings/me/profile` and the photo answer 409
  "The Administrator profile is fixed..."). Connectors and MCP clients use the same routes.
  A change made in the database directly is put back at the next start.
- It may add **one email address** for notifications, on any instance, `evlet serve` included:
  Settings, Profile asks for its current password (and a code when two-step sign-in is on),
  checks the address and saves it at once, with an audit row. Mentions and other notifications
  use it. Other people keep the usual rule (a confirmation link, development only). From the
  server shell, `evlet users set-email <instance> <username> <email>` sets anyone's address,
  audited as `cli`. Its password, two-step sign-in,
  sessions and personal preferences work as for anyone. Sign-in lockout applies too;
  `evlet unblock`, `evlet users set-password` and `evlet users reset-two-step` recover it.
- **Unlimited control.** It passes every role check: every model, row and field whatever the
  admin rules in the app files say, every action, move, prompt, report and print design, and every
  Controls page. It does not skip data rules: validation, read-only fields, state rules, period
  locks, foreign keys and transactions apply, its requests go through the normal authenticated
  routes and the audit log names it. API keys it creates still narrow it, and the Controls
  allowlist still applies.
- It belongs to its instance's database. Each tenant of a `TenantApplication` has its own,
  which can't sign in to another tenant, like any other account.
- With two or more admins, the "only active admin" rule counts admins who can sign in: the
  Administrator counts once it has a password.

### Ending access

Every revocation goes through one function, `LocalAuth.end_sessions(connection, user_id, *,
keep=None, keys=False)`. It always ends the person's browser sessions, their connected AI
assistants (access and refresh tokens) and their unused authorization codes. `keys=True` also
revokes their API keys.

| What happened | Browser sessions | AI assistants and codes | API keys |
|---|---|---|---|
| Password changed in Settings | Others end, this one stays | End | Kept, unless "Also revoke API keys" is ticked (`"revoke_keys": true`) |
| Controls: Sign out everywhere | End | End | Kept, unless "Also revoke API keys" is ticked (`"revoke_keys": true`) |
| Controls: password set, role change | End | End | Kept, unless combined with `"sessions": "end", "revoke_keys": true` |
| Controls: Reset two-step, `evlet users reset-two-step` | End | End | Revoked |
| Controls: Deactivate | End | End | Revoked, and stay revoked if the person is activated again |
| `evlet controls grant` (break glass) | End | End | Revoked |

The two choices show a checkbox, "Also revoke API keys (N active)", unticked by default; the
routes take an explicit `revoke_keys` boolean that defaults to false, and the audit row says how
many keys were revoked. Keys are kept by default because scripts usually belong to the person
on purpose. A two-step reset, deactivation and the break-glass grant are how an account is
taken back, so whatever the other party could have created always goes too.

## Roles

`evlet_roles` holds every role, with its realm. The realm decides where its users sign in:
desk roles on desk hosts, portal roles on portal hosts ([Frontends and routing](../concepts/routing.md)).

| Role | Kind | Realm | Default on a model without a rule |
|---|---|---|---|
| `admin` | framework | desk | Everything. Always opens Controls. |
| `editor` | framework | desk | Read, create, update, delete |
| `viewer` | framework | desk | Read |
| `portal` | framework | portal | Nothing until an app grants it. Never opens Controls. |

Framework roles can't be deleted. `public` is not a role in this table: public endpoints run
as it, no account can have it and no role can take its id. `controls` is reserved too.

A custom role has a base and a realm. Desk roles start from `editor` or `viewer`; portal
roles start from `portal` and never open Controls. On any model without its own rule, a
custom role gets its base role's rule from the app files, so a portal role sees what the app
grants `portal`. Overrides on a framework role do not carry over to custom roles based on it.
Users can have any role in the table; a portal user signs in on portal hosts only.

Apps can declare roles and name them in permissions:

```python
app = AppDefinition(models=(Lead,), roles={"sales": "editor"},
                    permissions={("sales", Lead): Rule(("read", "create"), scope=SCOPES["owner"])})
```

An app may declare a portal role too, `roles={"reseller": "portal"}`. Declared roles are
created on start when missing and can't be deleted in Controls. A role
that users still have can't be deleted; deleting one removes its permission overrides.

### Manage sites

**Manage sites** is a role flag like "Customize workspaces": admin always has it, portal roles
never do, and only admins turn it on or off for a desk role (Roles & permissions, `PATCH
/api/_controls/roles/<id>` `{"manage_sites": true}`, audited under Roles; the column `evlet_roles.manage_sites` comes with the framework migration `0022_manage_sites`). It gives the instance's
sites ([Site tools and Manage sites](sites.md#site-tools-and-manage-sites)): the `/api/_sites` routes and the site
tools of the instance MCP and Eva (`site_list`, `site_files_list`, `site_file_read`,
`site_files_write`, `site_publish`, `site_rollback`). It holds for the person's own sessions, their
API keys and the AI assistants acting for them, and it opens nothing else in Controls. Everyone
else gets 403 from the site routes, and the site tools are not listed for them. The role listing
reports it as `manage_sites`.

## MCP and AI

The AI group has four pages: **Eva**, **MCP**, **Usage** and **Tool log**. Each person needs
**Allow Eva** to use Eva and **Allow MCP**, set in Users, to connect an assistant; both are off
for new people and grant no record access. **Usage** shows tokens, requests, estimated cost in
AED, cost by day and by person, and the largest conversations by owner and number only. On
upgrade, people who had a connected assistant keep it. Turning it off signs out the person's
assistants at once. Changes are audited under Users. **Tool log** lists every tool call from
MCP clients and the API, with redacted inputs, for 90 days ([The Tool Engine](../reference/tools.md)).

## Audit log

`evlet_audit` is append-only: triggers refuse update, delete and replace. Users, roles,
overrides, connectors, email accounts, personal mailboxes (connect, disconnect, options), API
keys, AI assistants (consent, sign-out, "Can make changes", MCP settings), migrations and jobs all
write to it. Records (area `Records`) lists each migration run that recalculated posted records (actor
`cli`). Periods lists
each lock change and each `unlocked_periods` block (actor `python`). The Audit log page searches who, what and the detail, filters by area and pages
newest first, 50 rows at a time.

## API

| Route | Purpose |
|---|---|
| `GET /api/_controls/state` | Instance, apps, models, roles, routes, settings, attention list, recent audit rows |
| `GET/POST /api/_controls/overrides` | File value, override, who and when; save changes. `display.currencies` needs an admin |
| `GET/POST /api/_controls/users`, `PATCH /api/_controls/users/<id>` | Wraps `LocalAuth`: role, active, password, `{"sessions": "end", "revoke_keys": false}`. Each user row counts active `keys`. `GET` takes `offset`, `limit` (1–200, default 100), `q` (username contains), `active` (`true`/`false`) and `role`, and returns `total` for the filter plus `counts` (`all`, `active`, `inactive`) for the search |
| `/api/auth/users` | The older account routes, kept. They use the same access check, admin rules, fresh two-step code and audit rows; refused access is a 403 there |
| `GET/POST /api/_controls/roles`, `PATCH/DELETE /api/_controls/roles/<id>` | Roles, "Opens Controls", "Customize workspaces", "Manage sites" and descriptions |
| `GET /api/_controls/workspaces`, `PUT/DELETE /api/_controls/workspaces/<key>` | Workspace overrides: list, save, reset ([Workspaces](workspaces.md#workspaces-in-controls)). Admins and roles with "Customize workspaces" |
| `POST /api/_controls/fields/<Model>`, `DELETE /api/_controls/fields/<Model>/<x_name>` | Add or remove an instance field: `{name, type, label, help_text, tooltip, required, default, options, target}` |
| `GET/POST /api/_controls/naming/<Model>/counters` | Counters; set one with `{prefix, value, note}` |
| `POST /api/_controls/naming/<Model>/try` | `{values, series?}`: the matching series and name, and a check of each draft series. No counter changes |
| `GET /api/_controls/overrides/export?kind=&key=` | Export as code: `[{file, code}]` |
| `GET /api/_controls/routing`, `POST /api/_controls/routing/check` | Route table, hosts and proxy config; DNS and certificate check |
| `GET`/`POST /api/_controls/routing/hosts`, `DELETE /api/_controls/routing/hosts/<host>`, `POST .../<host>/check`, `POST .../<host>/status` | Hosts from data, admins only: list, add `{host, target}`, remove, check DNS, set `{status: "disabled" \| "pending"}` |
| `GET /api/_controls/jobs` | Schedules and recent jobs |
| `GET /api/_controls/unsaved`, `POST /api/_controls/unsaved/clear` | Unsaved changes: `{entries, bytes, oldest, limits, people}` (counts and sizes only); clear `{"days"}` older than that, audited |
| `POST /api/_controls/jobs/schedules/<name>` | `{active}`: pause or resume |
| `POST /api/_controls/jobs/schedules/<name>/run`, `POST /api/_controls/jobs/<id>/retry` | Run now; retry a failed job |
| `GET /api/_controls/audit?area=&q=&before=` | `{items, next, areas}`, newest first |
| `GET /api/_controls/periods` | `{models, scopes, locks, history}`: models with `Meta.period`, the records locks can be set for, every lock and the last 50 changes |
| `POST /api/_controls/periods` | `{"scope": null or {"model", "id"}, "date": "YYYY-MM-DD" or null}`: set or clear one lock. Admin only |
| `GET /api/_controls/connectors` | Declared connectors with their fields, and every saved connector and email account |
| `GET/PUT/DELETE /api/_controls/connectors/<id>` | One connector (`whatsapp`) or account (`smtp:accounts`): read, save `{"settings", "secrets"}`, disconnect |
| `POST /api/_controls/connectors/<id>/test`, `POST .../default` | Test within 10 seconds; make an outgoing account the default |
| `GET /api/_controls/mcp`, `DELETE /api/_controls/mcp/<id>` | MCP address, connected clients, 24-hour totals; sign a client out |
| `GET /api/_controls/tools?origin=&outcome=&tool=&q=&before=` | The Tool log, newest first, 50 rows a page |
| `PATCH /api/_controls/users/<id>` with `{"allow_eva"}` or `{"allow_mcp"}` | Allow Eva or Allow MCP, on its own, saved at once |
| `GET/POST /api/_controls/keys`, `DELETE /api/_controls/keys/<id>` | API keys: list, create `{"name", "user", "scope"}` (the key is in this reply only), revoke. `GET` lists live keys newest first: `limit` (1–200, default 100), `q` (name, prefix or username contains), `user` (exact username), and `before` with the previous page's `next_before` for the next page; the cursor does not move when keys are created or revoked |
| `GET/POST/PATCH/DELETE /api/_settings/me/mailbox` | The person's own mailbox: read, connect with a password, change options, disconnect. Sessions only |
| `POST /api/_settings/me/mailbox/oauth`, `POST .../sync` | Start a Microsoft 365 or Google sign-in (`{"provider"}`, answers `{"url"}`); sync now |
| `GET/POST /_/mail/callback`, `GET /_/mail/continue.js` | Where the provider sends the person back; the page posts the code from this origin |

