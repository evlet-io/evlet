# Change models in Controls

Administrators can change an installed app's models in Controls without touching its code:
labels, fields, layouts, naming, settings and more. These changes are stored as overrides.
[Controls](controls.md) describes access, roles and the rest of the page.

## Overrides

Overrides are stored in `evlet_overrides(kind, key, value)` and never change app files.
They can only make a rule stricter than the app files. Instance fields are an exception, since
Controls owns them: see [Permissions](#overrides) below. The password minimum and two-step sign-in
for people other than admins are another: they go either way ([Security](#security-rules)). Saving sends every change at once
(`POST /api/_controls/overrides`, `{"changes": [{kind, key, value}]}`, `null` resets); one
invalid change saves none, and the reply names each invalid item as `changes.<index>`.
Edits made while a save is in flight remain in the change bar for the next save, including
an edit back to the earlier value. Older configuration responses cannot replace newer saved state.
Review and Overrides describe both section-array layouts and layouts with side-panel visibility.
A value equal to the file value is removed instead of stored. A stored override that no
longer validates (after an app update, say) fails closed: a permission override becomes no
access for that role and model, a setting takes its strictest value, and a policy that can't
be built denies every role but admin. Each one is listed under Needs attention. Each save writes audit rows
and raises `evlet_config.version`; every process reads that version once per request or
job and rebuilds its `Policy` and settings when it moved. Open pages get a
`config.changed` event.

**Permissions** (kind `perm`, key `role|Model`, value
`{"ops": [...], "read": [...] | null, "write": [...] | null, "scope": id | null}`):
operations (`read`, `create`, `update`, `delete`, `activity`, `print`), readable and
writable fields must stay within the file rule. Stricter only applies to the fields declared in
app files. An instance field (`x_`, added by Controls) follows the record for every signed-in
staff role, that is every desk role: each one that reads the model reads it, and each one that
creates or updates the model writes it, also when the app rule lists `read_fields` or
`write_fields`. The file value on Roles & permissions includes it, so an override can hide it
from a role or make it read only, like any field. Adding a field also adds it to the field lists
of existing desk-role overrides, so it stays hidden from staff only where an admin unticks it.
Portal roles (customers) and public endpoints never get an instance field by default: an admin
grants it to a portal role with a permission override, and fields added later stay hidden from
it until ticked there.
The API, generated screens, API keys, exports and AI assistants all read fields through the same
`Policy`. Write needs read, and no access clears fields and
rows. Admin rules can't be overridden. The page shows the first four; `activity` and `print`
named in the file rule are kept on save. A role based on the
editor adds to Activity like the editor when its rule reads and updates the model ([Activity](activity.md)).
Row scopes are named presets: `created_by`, `owner`, `account_manager` and `assignee` (for
models with that field), `own_customer` and the app's own (`AppDefinition(scopes={...})`).
A row scope set in the app file can't be changed. The `own_customer` preset is
`permissions.own_customer` (with `field="id"` on the customer model itself): it reads the
user's links (`evlet_user_links`) that the session loads with each request, so a user with
no customer links sees no records. Link users with `evlet link-user` or
`LocalAuth.link_user`. An app scope may be a team scope (`Hierarchy(...).team(...)`) or an
`any_of(...)` scope; Controls offers it on every model it compiles for, that is, where its
fields and Links lead to the hierarchy model
([Team and hierarchy scopes](../concepts/permissions.md#team-and-hierarchy-scopes)).

<a id="security-rules"></a>**Security** (kind `setting`). The sign-in rules start from the instance's `config.py`, beside
`instance = Instance(...)`, or from `LocalAuth(security=...)` in an application built by hand:

```python
from evlet import Instance, Security

instance = Instance(name="acme", domain="erp.acme.com")
security = Security(password_min=8, admin_two_step=True, two_step=False, admin_sign_in=False,
                    session_hours=8, lockout=4)
```

| Option | Default | What it does |
|---|---|---|
| `password_min` | 15 | 1 to 64 characters. 1 means no rule: "1" is a valid password. |
| `admin_two_step` | `True` | Admin accounts, the Administrator too, must use two-step sign-in. Only config.py decides this. |
| `two_step` | `False` | Everyone else must use two-step sign-in. Controls can turn it on or off. |
| `admin_sign_in` | `False` | The sign-in page opens with the username `admin` filled in, so you type only the password (and a code when needed). |
| `session_hours` | 12 | 1 to 168. |
| `lockout` | 5 | 3 to 50. |

**Admins follow config.py only.** An account with the admin role always uses config.py's
`password_min` and `admin_two_step`; Controls can't change them. Change config.py and restart.
**Everyone else** starts from the same values, and Controls can change their password minimum and
two-step sign-in in either direction. Session length and lockout can only be made stricter.
Controls > Security shows the admin rules read-only above the settings it can change.

| Key | File value | Rule |
|---|---|---|
| `security.password_min` | 15, or `Security(password_min=...)` | 1 to 64, either direction, for everyone but admins. Applies to new passwords. |
| `security.two_step` | `False`, or `Security(two_step=...)` | On or off, for everyone but admins. |
| `security.session_hours` | 12, or `Security(session_hours=...)` | Down only, 1 at least. Sets the session and cookie length in every realm. Lowering it ends sessions already older than the new length, desk and portal alike. |
| `security.lockout` | 5, or `Security(lockout=...)` | Down only, 3 at least. Failed sign-ins per username (from any address) before it is locked for 15 minutes, and wrong current passwords per account in Settings. |
| `security.two_step_roles` | `[]` | Desk roles other than admin that must use two-step sign-in even with `security.two_step` off. A list that names admin drops it, since config.py decides for admin. These roles must use two-step sign-in ([Two-step sign-in](two-step-sign-in.md)) when the instance can keep secrets: people who have not set it up do so at their next sign-in (trust on first use), and Controls needs a verified session. |
| `security.controls_two_step` | `True` | Every desk role other than admin that opens Controls must use two-step sign-in, like the roles in `security.two_step_roles`. On by default. Only an admin can switch it off (others get 403). Turning "Opens Controls" on for a role then requires it for that role at once. |
| `security.controls_ips` | `[]` | IP addresses and ranges. |

## Models

The Models page changes fields, the form layout and the list view of each model on this
instance. These are overrides too, saved with the change bar.

**Fields** (kind `field`, key `Model.field`). The value holds only what changed:

| Prop | Rule |
|---|---|
| `label`, `help_text`, `tooltip`, `placeholder` | Text of at most 200 characters (80 for a label). A label can't be empty. |
| `hidden` | Left out of forms and lists. The API still returns the field. A required field can't be hidden. |
| `required` | Can be turned on, not off. Rows saved before stay empty until someone edits them; an API create or update must fill the field (see below). |
| `read_only` | Can be turned on, not off. No role can write it through the API; actions and server code still can. |
| `default` | Must pass the field's own check. New records only. Links take no default. |
| `options_add` | Choice fields: new options in lowercase letters, digits and underscores. |
| `options_hidden` | Choice fields: options from the app hidden from new values. A record that holds one keeps it, and saving it unchanged is allowed. One option stays shown, and the default from models.py can't be hidden until another default is set. |

**Turning on required affects existing records.** Records saved before keep an empty value.
The next time anyone changes such a record through the API, the PATCH must also fill the
field, even when it only changes something else; otherwise it is refused with "This field is
required" (422). Actions, jobs and other app code are not checked. Fill old records first, or expect
people to be asked for the value the next time they save one.

A field can't be made both required and read only without a default, since no one could then
create a record.

Fields the app or the server fills (calculated fields, State, Sequence and naming fields) take
only the label, help text, placeholder and hidden. A field declared with `default=CurrentUser` keeps
that default; Controls can't replace it with a fixed value. Required and hidden options apply to what people
send through the API (create and update, legacy and document models alike); actions, services, jobs
and other app code may still leave a field empty or set a hidden option. Read only applies to every
role in the API. Added options and defaults apply on every write path. `/api/schema`
shows the merged values (`choices` lists the shown options and `retired_choices` the hidden ones);
sections and labels of fields a role can't read are left out.

**Form layout** (kind `layout`, key `Model`): `[{"title": ..., "fields": [{"name": ..., "width": 6 | 12}], "collapsible": true, "collapsed": false | true | "empty"}]`,
1 to 12 sections, each with a title and at least one field, each field placed once. Fields placed nowhere, such as a field an
app adds later or an instance field, go to an Other section that starts closed, as for a declared `Meta.layout` (added
when the layout has none). Without either, the default Details group takes every field. Section ids stay positional (`main_details`, `section_2`, ...).
A saved layout that no longer fits (a field removed since, or an item written wrong) still applies: each orphaned or
wrong item, such as an unknown field, a field placed twice, a bad option, an empty section or an unknown side panel
name, is left out and listed as a problem on the Overview ("Part of the Lead layout is ignored"), and the fields it
would have placed go to Other; saving such a layout is refused. Problems the app's own `Meta.layout`
ignores are listed there too ([Record layouts](record-layouts.md)).
The browser renders forms from this layout; `width: 12` makes a field full width.
Each section has **Can collapse** (`collapsible`) and **Starts**: open (`collapsed: false`), closed (`true`)
or closed when empty (`"empty"`), as `evlet.Section` has ([Collapsible sections](record-layouts.md#collapsible-sections)).
Both are optional and kept only on sections that can collapse, so layouts saved before them still load, as
sections that always show. A Starts value other than these, or Starts on a section that can't collapse, is refused.
**Fields go** sets `"flow": "columns"` (down each column) on a section; across, then down (`rows`) is the default and
is not stored. Fields and sections move by dragging their grip with a mouse or a finger, or from the keyboard: Space on a
grip lifts it, the arrow keys move it (across section edges), Space drops it and Escape puts it back, each step
announced to screen readers. The arrow buttons still work.
Record pages have no tabs: a layout is saved as the plain list of sections, or as `{"sections": [...], "panel":
{...}}`. A saved layout with a record tab order (`tabs`, `default_tab`) keeps its sections and panel; the tab
order is dropped, and sending one is refused. For a model whose `Meta.layout` declares `Main` or blocks
([record layouts](record-layouts.md)), Controls moves fields and sections; the layout's blocks stay as the app
declares them, a section keeps its place by title, and a section Controls adds goes last. Each model in
`GET /api/_controls/state` lists its record parts in `tabs` (Activity, Details, its child tables and
Related), the names the side panel can hide.
**Side panel**: what a record shows when a list opens it in a side panel. Each section, field and record part (Details aside) has
a panel button, pressed while it shows there; the Side panel card has the summary strip, Files and Record info (the record footer). A layout
that sets this is saved as `{"sections": [...], "panel": {"sections": [...], "fields": [...], "tabs": [...], "blocks": [...]}}`,
each list naming what the panel hides (`blocks` from `summary`, `key_fields`, `files` and `info`). `panel` replaces the
app's `panel=False` flags and `Meta.panel` for this instance, keeping the order `Meta.panel` gives; `{}` shows
everything; a layout without `panel` leaves it to the app, whose choice the toggles start from. Unknown names or a name
given twice are refused. It is stored with the layout and needs no migration. Renaming a section keeps its choice;
removing an instance field drops it. `/api/schema` names only fields the role can read. Hiding is display only: the
same field, row and action checks apply, and the full page shows everything.

**List view** (kind `list`, key `Model`): `{"columns": [...], "page_size": 25 | 50 | 100, "sort": "field" | "-field", "open_in": "page" | "panel"}`,
1 to 8 columns. `/api/schema` drops the columns a role can't read and gives `page_size`, `order_by` and `open_in`.
`open_in` (Open records in) is optional: a list view saved without it keeps the model's `Meta.open_in`.
`list_tabs` (Tabs by) and `list_tab` (Opens on) are optional too and follow the rules of `Meta.list_tabs` and
`Meta.list_tab` ([List tabs](lists.md#list-tabs)): a State, Select or Link field of the model, or `null` for no tabs, and
`"all"`, one of its values or a linked record's title. `list_tab` needs `list_tabs`. A list view saved without them
keeps the model's tabs, and a saved field that is later removed falls back to them. The export writes them as
`Meta.list_tabs` and `Meta.list_tab` notes.
The sort is also the server's order for a list request that names none, when the role can read it.

### Instance fields

Add field creates a column on this instance only, named `x_` plus a slug, 40 characters at most.
App models can't declare `x_` names, so an app never clashes with one, and app migrations and
schema checks leave the columns listed in `evlet_custom_fields` alone. A name may not match an
existing column ignoring case, a Reference's `<name>_model` and `<name>_id` included. Types: Text,
LongText, Integer, Decimal, Currency, Date, Boolean, Select and Link.

Adding and removing save at once, one at a time: a SQLite backup into `data/backups/` (next to the
database file), then `ALTER TABLE` in a transaction with the definition in `evlet_custom_fields`, an
audit row and a new config version. Model classes from app code are never changed: each database
keeps its own set of instance fields (with the options Controls added and its naming series) and
makes it active for each request, job and transaction, so applications that share model classes
stay apart. A change waits for every request, job and event page in flight in its process and holds
new ones until it is done, so one slow request delays it; add and remove fields at a quiet time.
Requests that start after it see the new set; other processes pick it up when they see the new version. A record keeps the instance fields
it was built with, so reading them works after its transaction ends; instance fields are read only on
a record, like other fields (use `Database.update`). Code outside a request, job or transaction, such
as a thread started inside a request or a record built before it is written, runs inside
`with database.activated():` to see the instance fields. A
required field needs a default when the table has rows; the default fills them. Required is asked
for on people's API writes only, so app code that does not know the field keeps working. Removing drops the column and takes the field out of every override that names it:
its own field override, list columns and sort, layout, permission field lists (a role left with no
readable field loses access) and naming series that use it. Removal needs SQLite 3.35 or later; on
an older SQLite the page says so and only adding works. Each tenant has its own instance fields.

Instance fields are plain values. No formula reads them, so finite calculation plans leave them
out, and `Recompute` neither names nor changes them; it still skips records in their released set (unless an
admin migrates with `--recompute-posted`). A
released or locked record follows the same write rules for an instance field as for any other field.

### When an override no longer applies

An override that fails its check on start fails closed and is listed under Needs attention:
a field override makes the field read only for every role until it is fixed or reset; a layout,
list or naming override falls back to the app file. A naming series whose condition names a
field that no longer exists is skipped, and the rest of the list still applies.

## Naming

Models with `Meta.naming` (see [Document numbers](sequences.md#naming-series)) appear on the
Naming page. The series list is an override (kind `naming`, key `Model`):
`[{"id", "label", "format", "when"}]`. Series are checked from the top and the first whose
condition matches names the record; the last series has no condition, and only it. Conditions
and formats are checked when saved and again on start.

Counters are instance data and save at once. Each shows its current value, the next name and the
last change: the last name issued and who issued it, or "Set by hand" with its reason. Setting a
counter needs a reason, writes an audit row and can't go below the number in the last issued
name. Try it shows which series a record would use and its name; it never changes a counter.

## Apps

Read only. Each app shows its version, source, models, frontends,
connectors, schedules and number of permission rules. Apps are installed from the server shell
(`evlet install <app> --instance <name>`), never from the browser.

When an app's source no longer matches `apps.lock`, it is waiting to be migrated. The page and
Needs attention show the command; migrations never run from the browser. Stop the server first,
since Evlet never changes the database under a running server, then run `evlet migrate <name>`
on the server. It takes a backup into `data/backups/` before the migrations. If a server still
runs the version it started with, the page says to restart it.

## Routing

Hosts & routing, read only. The route table (`RouteTable.rows()`) with each row's sign-in realm, source and
locked state, and the hosts: the primary host, each sub-host and the sign-in realm it serves
(`RouteTable.realm`). Proxy config and the host check (DNS, the same report as
`evlet proxy --check`, and the certificate of each host that points here) are on Proxy & TLS and use `evlet proxy`.
Both need a primary host (`routes.py` or `Instance.domain`); without one the page shows why.
Each person can check hosts once every 10 seconds, and each DNS lookup gives up after 5 seconds.
Change routes in the instance's `routes.py`.

**Hosts from data** ([Hosts from data](hosts-and-realms.md#hosts-from-data)) are the one part admins change here:
Add host (a hostname and the static or server frontend it serves, such as `site.www`), and per host
Check (its DNS; a pass makes a pending host active), Disable or Enable, and Remove. Each change is
saved at once, audited under Hosts and served by every process within about a second, without a
restart. Other roles that open Controls see the hosts but get 403 on these routes. A row the route
table skips is listed under Needs attention with the reason.

## Unsaved changes

What people left unsaved on records ([Unsaved changes](../reference/ui-record-page.md#unsaved-changes)): the total number of
entries and their size, the oldest entry and, per person, their count, size and latest entry.
Never what was changed. "Clear entries older than N days" deletes them now and writes an audit
row (area Records).

The limits are settings, saved through the change bar like the others, each in a safe range:

| Setting | Default | Range |
|---|---|---|
| `unsaved.server_days`: server entries are deleted after | 30 days | 1 to 90 |
| `unsaved.server_entries`: entries per person on the server, oldest dropped | 200 | 10 to 1000 |
| `unsaved.browser_days`: unsaved new records kept in the browser for | 7 days | 1 to 30 |
| `unsaved.browser_entries`: unsaved new records per person in one browser | 20 | 1 to 50 |
| `unsaved.entry_kb`: the largest entry; a larger one stays only in the open tab | 256 KB | 16 to 1024 |

Expired and over-cap entries are removed at every server start and daily by the framework
schedule `evlet_unsaved_purge` (listed with the app schedules when jobs run), 500 rows at a time.
Each person's cap also applies as soon as they leave a record. The browser removes its own
expired and extra entries when the app loads.

## Overrides

Every saved override with the app file value next to this instance's value, who changed it and
when. Reset goes through the change bar like any other change. Instance fields are listed too;
they are removed on the Models page.
An existing override whose model, field, role, naming definition or state target was removed
can still be reset. The reset is audited and publishes a configuration change; new values for
missing targets remain invalid, and admin-only settings still require an admin.

**Export as code** (`GET /api/_controls/overrides/export`, or `?kind=&key=` for one) returns
`[{file, code}]` grouped by the file each change belongs in:

| Kind | File | Code |
|---|---|---|
| `perm` | `apps/<app>/<package>/permissions.py` | `rules = {("editor", Lead): Rule(operations=..., read_fields=..., write_fields=..., scope=...)}`. The `own_customer` preset is written as the public `own_customer()`, or `own_customer(field='id')` on the customer model |
| `field`, `custom`, `naming`, `layout`, `list` | The file that declares the model, such as `apps/notes/models/item.py` | The field lines as models.py writes them, with the changes merged in, and the `Meta` options: `naming = Naming(...)`, `layout = (Section(...), ...)` with `tabs` and `default_tab`, and `list_fields`, `open_in`, `list_tabs` and `list_tab`. Pasted into the model, they reproduce the layout and list overrides. A model with a [record layout](record-layouts.md) gets its whole `layout = (Tab(...), ...)`, with the Controls sections in place. Field widths (set by the field type) and a list's page size and sort have no `Meta` form, so they are comments. Instance fields keep their `x_` name; rename them while moving them, since apps can't declare `x_` names. Hidden options are a comment. Arguments set in code, such as a callable default or validator, are written as `...` with a comment to copy them from models.py, so the code always compiles. |
| `setting` | `instances/<name>/routes.py` or `config.py`, or the app's `hooks.py` | `ControlsAccess(allow_ips=...)` for `security.controls_ips`; `security = Security(...)` for session length, lockout, minimum password length and `two_step`, which config.py reads (in config.py `password_min` applies to admins too, as the block's comment says) (the block keeps what config.py sets today with the overrides on top; restart, then reset the overrides); `two_step_roles = (...)` for `security.two_step_roles`, `controls_two_step = False` for `security.controls_two_step`, `assistants = {'mcp.rate': 30, ...}` for `mcp.*` and `mail = {'mail.personal': True}`, with their full keys. config.py does not read those four yet, as each block's comment says. A paused schedule is a comment beside the app's schedules |

Paste the code, deploy, then reset the overrides. Overrides that no longer apply are left out.
For `security.controls_ips`, exported `ControlsAccess.allow_ips` is the intersection of the
route file and the saved restriction, with `require_two_step` preserved. If two nonempty
allowlists have no overlap, export refuses with instructions to reconcile them manually:
an empty exported allowlist would mean unrestricted access, not deny-all. Keep both current
restrictions until that reconciliation is complete.

**MCP & AI** (kind `setting`) is described under [MCP and AI](controls.md#mcp-and-ai).

