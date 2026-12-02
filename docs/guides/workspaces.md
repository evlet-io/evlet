# Workspaces

A workspace is a named sidebar. Inside it the sidebar has three levels: **section titles** (`NavSection`,
bold, in capitals, never collapsing), **parents** (a `NavGroup` with its icon on a tile in its colour, or a
`Shortcut` placed directly in a section, which is a parent that is a link) and their **children**. An
optional **Home** sits above every section. An app can declare none, one or several workspaces.
`/api/schema` gives each role its own view of them under `workspaces`, and the sidebar draws them
([below](#sidebar-and-workspaces)).

```python
# apps/projects/workspaces.py
from evlet import NavGroup, NavSection, Shortcut, Workspace
from .reports import SalesByCustomer

PROJECTS = Workspace('Projects', icon='kanban', home=True, groups=(
    NavSection('Build', items=(
        NavGroup('Projects', icon='kanban', color='teal', items=(
            'project',                                                   # a model's list
            Shortcut('project', view='board', label='Board'),            # its board (Meta.board)
            Shortcut('task', filters={'done': False}, label='Open tasks',
                     icon='list-checks', badge={'priority': 'high'}),    # a child's icon and badge
        )),
        Shortcut('customer', icon='users', color='violet'),             # a parent that is a link
    )),
    NavSection('More', items=(
        NavGroup('Reports', icon='chart-column', items=(
            Shortcut(report=SalesByCustomer),                            # a report
            Shortcut(api='projects.quick_invoice', label='Quick invoice'),  # an @api prompt
            Shortcut(url='/reports', label='All reports'),               # an app path, opened in place
        )),
        Shortcut(url='https://docs.example.com', label='Docs', icon='file-text'),  # opens in a new tab
    )),
))
```

An app package declares them in `workspaces.py` (or a `workspaces/` package). Discovery collects
every module-level `Workspace` there, in the order they are defined, as it finds models and
reports. An application built by hand passes `Application(workspaces=(...))`, and a legacy app
`AppDefinition(workspaces=(...))`. The Playground declares Sales, Projects and Company
(`examples/playground/workspaces.py`).

Each app has one source of workspaces. A legacy app's `AppDefinition(workspaces=...)` list is the
whole list: a legacy app is never discovered, so a `workspaces.py` its `hooks.py` imports adds
nothing it does not list. A `Workspace` imported from another app (`from notes.workspaces import
DESK`) belongs to that app and is not collected again, as for models and reports. The same
`Workspace` listed twice is registered once. Two different workspaces with one key are refused, and
the message names both and where each comes from (`app tasks (AppDefinition)`,
`app notes (notes/workspaces.py)` or `Application(workspaces=...)`).

- `Workspace(label, *, key=None, icon=None, groups=(...), home=None)`. `key` defaults to the label in lowercase
  with underscores (`'Sales desk'` is `sales_desk`); give one when the label has no Latin letters. `groups`
  takes `NavSection`s and `NavGroup`s; a `NavGroup` outside a section is a parent with no title above it, so
  workspaces declared before sections keep working. `home=True` puts **Home** (a house icon) directly under
  the Workspace switcher, above every section, opening the start page; a model name or a `Shortcut` makes
  Home open that instead (it takes no icon, colour or badge). Home is never inside a section or a group and
  never lower down.
- `NavSection(label, *, items=(...))`: a section title. Its items are `NavGroup`s and parent links (a model
  name or a `Shortcut`). It has no icon and never collapses.
- `NavGroup(label, *, icon=None, color=None, items=(...))`: a parent. `color` is one of `blue`, `green`,
  `amber`, `rose`, `violet`, `teal` and `slate`; without one the browser picks a stable colour from the key.
  Its children take its colour, which is not configurable on a child.
- **`home` is reserved.** No workspace key, section, group or item label may be "home", and no model may be
  stored as `home`. Controls refuses a group or a custom workspace keyed `home` too.
- An item is a model name (`'project'`, the storage name or `app.ClassName`), or a `Shortcut` that
  names exactly one target:
  - `Shortcut(model, view=None, filters=None, label=None)`: a model given by name or class. `view`
    is `'list'` (the default) or `'board'`, for a model whose `Meta.board` names its State.
    `filters` is a filter object (`{'docstate__in': ['planned', 'active']}`) or a list of conditions,
    the forms a list request takes; it needs a `label`.
  - `Shortcut(report=SalesByCustomer)` or `Shortcut(report='SalesByCustomer')`: a registered report.
  - `Shortcut(api='projects.quick_invoice', label='Quick invoice')`: an `@api` endpoint whose prompt
    opens over the page ([Prompts and bound records](prompts.md)). It needs a label.
  - `Shortcut(url='/reports', label='All reports')`: an app path starting with `/`, or an `http` or
    `https` address. `javascript:`, `data:` and every other scheme are refused. It needs a label.
  - `label` replaces the model's plural name, or the report's title.
  - `icon=` replaces the kind's icon, on a parent link or a child.
  - `color=` goes only on a parent link (a `Shortcut` directly in a `NavSection`); on a child it is refused.
  - `badge=` is a filter, in the forms `filters` takes, on a model child inside a `NavGroup`. Its bounded
    count shows beside the child ([Badges](#badges)). Parents never show a badge.
  - `new_tab=` goes with `url`: it opens the address in a new tab, with the open-externally icon at the end
    of the row. It defaults to `True` for an http(s) address and `False` for an app path, so
    `Shortcut(url='/docs', label='Docs', new_tab=True)` opens Docs beside the app.
- `icon` is an icon name from the browser's set, such as `receipt` or `users`.

**Checked when the application is built.** Each problem fails with a message that names the
workspace, the group and the item: an unknown model, report or endpoint; a child table, a ledger model
or a model with `Meta.api = None`; a board for a model without `Meta.board`; a view other than list
or board; filters on unknown fields, with operators the field does not take, with values the field
refuses or on fields of linked records (the same checks a list request makes); a URL that is not an
app path or an http(s) address; an empty or over-long label; two workspaces with one key; two
items with one key in a workspace; a badge filter the model's fields refuse; a colour that is not a tint;
a colour on a child or a badge on a parent; and the reserved `home`.

**Keys.** Keys are stable, so the browser can remember choices and Controls can refer to items:

| What | Key |
| --- | --- |
| Workspace | `key`, or the label as above. An automatic workspace has its app's name (`app` for an application built by hand) |
| Section | The label in lowercase with underscores, unique in its workspace |
| Group | The label in lowercase with underscores, unique in its workspace. A parent link's key is its item's key with `:` as `_` (`model_customer`, `url_docs`) |
| Home | `home` |
| Model item | `model:<name>`; a shortcut with a label, view or filters adds `:<label>` (or `:<view>` without a label): `model:task:open_tasks`, `model:project:board` |
| Report, endpoint, URL | `report:<name>`, `api:<endpoint>`, `url:<label>` |

**Each role sees only what it can open.** An item is left out when the role can't read the model,
can't read the State a board follows, can't filter on a field the shortcut's filters name, can't run
the report or can't call the endpoint. A group left with no items is hidden, and so is a workspace
left with no groups. URL items always show; the page they open checks access itself.

**An app that declares no workspace** gets one automatic workspace, keyed by the app's name and
labelled with its title. It groups the app's models as the sidebar does today: **Documents** (a
model with a State or child rows), **Records** (the rest), then **Reports** (the app's reports,
those without a group first).

```json
"workspaces": [
  {"key": "projects", "label": "Projects", "icon": "kanban", "app": "projects", "source": "declared",
   "home": {"key": "home", "kind": "home", "label": "Home", "icon": null},
   "groups": [
     {"key": "projects", "label": "Projects", "icon": "kanban", "color": "teal",
      "section": {"key": "build", "label": "Build"}, "link": false, "items": [
       {"key": "model:project", "kind": "model", "label": "Projects", "model": "project", "view": "list", "filters": null,
        "icon": null, "badge": false},
       {"key": "model:task:open_tasks", "kind": "model", "label": "Open tasks", "model": "task", "view": "list",
        "filters": [["done", "eq", false]], "icon": "list-checks", "badge": true}]},
     {"key": "model_customer", "label": "Customers", "icon": "users", "color": "violet",
      "section": {"key": "build", "label": "Build"}, "link": true, "items": [
       {"key": "model:customer", "kind": "model", "label": "Customers", "model": "customer", "view": "list",
        "filters": null, "icon": "users", "badge": false}]},
     {"key": "reports", "label": "Reports", "icon": "chart-column", "color": null,
      "section": {"key": "more", "label": "More"}, "link": false, "items": [
       {"key": "report:SalesByCustomer", "kind": "report", "label": "Sales by customer", "report": "SalesByCustomer", "icon": null},
       {"key": "api:projects.quick_invoice", "kind": "api", "label": "Quick invoice", "api": "projects.quick_invoice", "icon": null},
       {"key": "url:all_reports", "kind": "url", "label": "All reports", "url": "/reports", "icon": null, "new_tab": false}]}]}
]
```

`source` is `declared`, `automatic` or `custom` (added on this site, with `app` null). `filters` is
always in the list form a list address carries (`?f=`), or null. Groups stay one flat list, in order, so the
site overrides below keep working on groups and items: each says its `section` (null outside one), its
`color` (null: the browser picks one) and whether it is a `link`, a parent that opens its one item. `home` is
null without one; its `kind` is `home` (the start page) or the kind of the item it opens. `badge` says only
that a badge is declared and this role may filter by it: the filter itself stays on the server. Hiding an
item is never a permission: every route checks access as before.

## Badges

`GET /api/_nav/badges?workspace=<key>` answers `{"badges": {"<item key>": {"count", "more", "partial"}}}` for
the badges this role sees in that workspace. It only reads, in one snapshot, and the browser asks lazily:
once the sidebar shows the workspace, again when the workspace changes, and on navigation at most every 30
seconds. Each count is bounded so it never reads a large table in full:

- The window is the **newest 1,000 rows** of the model (by id). At most these are read per badge.
- In the window, the role's **row scope**, the shortcut's filters and the badge filter apply, and the count
  stops at **100**. 100 or more reads **99+** (`more`).
- Fewer than 100 reads the number found. When the model holds more than 1,000 rows, that number is what the
  window held (`partial`, with the tooltip "Among the latest 1,000"). 0 shows no badge.
- An item the role can't open has no badge, and a badge whose filter fields the role can't filter by is left
  out while the item stays. An unknown workspace is 404.

**Customizing a workspace on one site.** Admins, and roles with "Customize workspaces" on in Controls,
can reorder, hide and rename groups and items, rename a workspace, add shortcuts and add whole
workspaces for the site, and reset any of it. These are site overrides, stored and audited like the
other Controls overrides ([Workspaces in Controls](#workspaces-in-controls)). `/api/schema` gives the effective
workspaces: the declared ones, then the site's overrides, then permission filtering. An override can
never show a role something it can't open: a shortcut to a model a role can't read stays hidden for
that role.

## Sidebar and workspaces

The sidebar starts with the Workspace switcher, then Home (when the workspace declares it), Docs, Eva, and
the workspace's section titles, parents and children. The Evlet brand is in the top bar
([Top bar](../reference/ui-shell.md#top-bar-search-and-explorer)).

- **Workspace switcher.** A compact button at the top of the sidebar, as wide as it: the
  current workspace's icon on a 20 px tile in its colour (6 px corners), its name in the normal text colour and
  the up-down chevrons (`chevrons-up-down`), in a box 32 px tall, as tall as the search box, with a 1 px border
  and the list card's 6 px corners and light shadow. Collapsed, it keeps its chevrons only. Hover gives it a light grey
  background; while its menu is open the border is stronger too. Its tooltip and accessible name
  are "Workspace: Sales". A click opens a menu below the button, aligned to its left edge (moved left
  to stay on screen), as wide as the other menus, flat, with 4 px corners. It lists one row per
  workspace, with the workspace's icon and name; the current one is in the accent colour with a check.
  For people with access, a divider and **Customize** follow. Arrow Up and Arrow Down move through the
  rows (wrapping at either end), Home and End jump to the first and last, Enter opens one, and Esc
  closes the menu and gives focus back to the button. The menu is a `menu` of `menuitemradio` rows.
  The collapsed sidebar keeps its chevrons only.
  Opening a workspace shows its sections and opens its first shortcut.
- **The workspace stays put.** Opening a page of another workspace (a link, Back, the search palette,
  a related record) keeps the current workspace and its sidebar; nothing is marked there, since no
  shortcut matches. The breadcrumb shows where the page belongs: its first crumb names the page's own
  workspace (the first declared one holding a shortcut to it), such as "Billing › Invoices › INV-…",
  as a link to the page. Clicking it shows that workspace, the page staying open. When the page's own
  first crumb has the workspace's name (a report's "Reports" in the Reports workspace, a record's
  "Projects" list in the Projects workspace), the two are one crumb: "Reports › Projects › Projects by
  stage". That crumb keeps the page crumb's link and opens it, then shows the workspace. The switcher and
  that crumb are the only things that change the workspace. The workspace is kept per browser tab in
  sessionStorage (`evlet.<username>.nav.workspace`), so a reload keeps it and a new tab does not. A tab
  without one (a new tab, a pasted link, a bookmark) opens on the page's own workspace; a page no
  workspace holds, such as the start page, opens on the person's last choice, kept on the device in
  localStorage under the same name. Blocked storage falls back to the page's workspace.
- **Home** sits directly under the switcher, above Docs and every section, with no title or parent: a house
  on a grey tile and "Home". It opens the start page, or what `home=` names.
- **Section titles** (`NavSection`) are bold, in capitals, with no icon, and never collapse.
- **Parents** show their icon on a 24 px tile in their colour (the tint's light ground and strong ink), their
  label and a chevron. Each one is open until the person closes it; the closed ones are kept per person in
  browser storage (`evlet.<username>.nav.closed`). Blocked storage only means nothing is remembered. Parents
  show no count or badge. A closed parent holding the open page keeps a bolder label. A **parent link** opens
  its item directly, with no chevron or children.
- **Children** sit under their parent on a thin vertical guide line, each starting with its icon (its own, or
  its kind's, [Navigation icons](#navigation-icons)) in the parent's colour. The one the page opens exactly
  (a list with its view, tab and filters, or a report) is a white card with a 1 px border, the list card's 6 px
  corners and no shadow, and a semibold label, and the guide line is marked at its height by a short bar in the parent's colour. A child with a
  badge shows its [bounded count](#badges) at the end of the row, else its record count when the person
  turned counts on.
- **New-tab items** (an http(s) address, or `new_tab=True`) end with the open-externally icon.
- **Hover** on any row is a light grey.
- **The sidebar** is a light grey (`--bg-subtle`), lighter than the main area (`--page-bg`), with a border on
  its right; the top bar and the cards are white. Dark themes keep the same structure.
- The collapsed sidebar shows each child's icon with its name in a tooltip, and each parent link's tile;
  section titles and parent headings give way to a thin rule, and badges are hidden. The round button on the sidebar's
  edge, just above the account card, collapses and expands it (and `[`). So does a click anywhere on the
  sidebar's border line: the pointer turns to a left-right arrow there and the line darkens a little. The line is
  for the pointer only; the round button and `[` stay the keyboard's way. On phones the sidebar is the
  drawer, opened from the top bar's menu button: the brand at its top, then the switcher and the navigation.

**Where the sidebar comes from.** `workspaceNav()` in `app/workspaces.ts` maps the schema's
`workspaces` (Workspaces): each group is a section (with its icon, `layers` without
one) and each item a shortcut. A model item opens its list, with `view=board` for a board and its
filters in the list address: an equality on the field of the list tabs (`Meta.list_tabs`) opens that
tab, and the rest go in `?f=` in the form the list's filter rows write back (a Boolean equality is
"is yes" or "is no", a Select equality is "in"). A report item opens its page, an endpoint item opens the
prompt it returns over the page (`openService`), and a URL item opens its address (an http(s) address in a new tab).
A shortcut opens exactly what it names. A model item without a tab of its own, on a list whose default
tab (`Meta.list_tab`) is not All, says `?tab=all`, so clicking "Projects" opens the plain list on All,
not on the default tab. Only a shortcut that declares `view` or `filters` applies them. The list keeps
no saved per-person view or filter to restore, so nothing else applies. Reached any other way (search,
a link, the start page, the breadcrumb), the list has no `?tab=` and opens on its default tab. Clicking
a shortcut to the list already on screen opens what the shortcut names there too.
Workspaces added in Controls (`source` custom) show like the others. The remembered open sections and
the chosen workspace use the workspace and group keys.

**The active shortcut** follows the address, by exact match. On a list, the path and the view, tab and
filters must be exactly the shortcut's, none more and none fewer; search, sort, page and the order
of the parts don't count. So `/app/task?f=[["done","no",null]]` marks "Open tasks" and
`/app/task` marks "Tasks", while another filter or tab marks neither. A tab the address names on
arrival stays in it, the default one too, until another tab is chosen, so a shortcut to the default
tab stays marked after its click. The list reached without `?tab=` (search, a link) shows its default
tab and marks no shortcut, nor its section. A record page (a record, a new record, a record's view)
marks none either, nor its section, and so does a record open in the list's side panel (`?open=`,
a new one included); closing the panel marks the list's shortcut again. On a tie, the shortcut of the workspace on screen wins, so a list two workspaces share
keeps the sidebar as it is. A URL shortcut is marked only on its own address, every query part
included: "All reports" at `/?explorer=reports` is not marked on another Explorer view or on the root.

An older server without `workspaces` gets the fallback: one workspace per installed app (the first
part of each model's `resource`, such as `showcase` in `showcase.Project`; models without one form a
workspace named after the application), with **Documents** (models with a State or a Table),
**Records** (the others) and **Reports** (the app's reports) sections. Both feed one shape:

```ts
{ workspaces: [{ key, label, icon, source?, sections: [{ key, label, icon, count?, items: [{ key, label, href, kind, icon, model?, api?, external? }] }] }] }
```

## Customizing workspaces

Admins and roles with **Customize workspaces** see **Customize** at the bottom of the switcher menu. Nothing in the
session says who has it, so the first time the menu opens the browser asks
`GET /api/_controls/workspaces` once; the route answers everyone else 404 and nothing shows. Customize
opens a dialog on the current workspace (a picker switches to another):

- Drag a grip, or focus it and press Space then the arrow keys, to reorder groups, and to reorder
  items or move them to another group.
- The eye hides or shows a group or an item; a hidden one stays in the list, struck through.
- Each name is an input: renaming a workspace, group or item sends only names that differ from the
  declared ones. Each item shows its kind's icon; there is no icon to choose per item.
- **Add shortcut** in a group adds a list (with List or Board and optional filters as JSON), a
  report or an address, with an optional label (needed for an address). **Add group** adds a
  group, and **New workspace** starts a custom workspace whose key comes from its name.
- **Save** sends the whole override with `PUT /api/_controls/workspaces/<key>`, or resets when
  nothing differs from the declared workspace. The server checks everything again; a 422 shows each
  problem beside the row its path names (`groups.0.items.2.shortcut`). After a save the browser reads
  `/api/schema` again and the sidebar follows at once.
- **Reset to declared** (or **Remove workspace** for a custom one) asks first, then sends `DELETE`.

Hiding is never a permission: every page still checks access, and the schema filters items for
each role after the override. Changes need a recent two-step code where Controls asks for one.

## Navigation icons

A shortcut's icon comes from what it opens unless the item names its own (`Shortcut(icon=...)`), so every
list looks alike and an app has nothing to set. `app/nav-icons.ts` is the one map; the sidebar, the collapsed sidebar, the
workspace editor, the Explorer cards and the search palette all read it. Group and workspace icons
stay as declared. Every name is in the browser's icon set (`ui/icon-data.ts`); where the ideal icon
is missing, the closest one stands in (a prompt uses `sticky-note`, a dashboard `activity`).

| Kind | Icon | Used for |
| --- | --- | --- |
| List | `list` | A model's list, filtered or not |
| Board | `square-kanban` | A model's board (`view='board'`) |
| Report | `chart-column` | A report, and Explorer report cards |
| Dashboard | `activity` | Dashboards, when there are any |
| Prompt | `sticky-note` | An endpoint's prompt opened over the page |
| Link | `link` | An app path or an http(s) address |

| Shell element | Icon |
| --- | --- |
| Docs | `file-text` |
| Explorer | `layout-grid` |
| Search | `search` |
| History (recent records) | `history` |
| Notifications | `bell` |
| Help (shortcuts) | `circle-help` |
| Settings, Controls | `settings`, `sliders-horizontal` |
| Account | `user` |
| Workspace (its row in the switcher menu) | `layers` (when the workspace declares none) |
| Customize | `pencil` |
| Explorer views: Reports, Data, Dashboards, Ledger reports | `chart-column`, `table-2`, `activity`, `receipt` |

## Workspaces in Controls

Site overrides of the app's workspaces. They are stored in
`evlet_overrides` with kind `workspace` and the workspace key, never change app files, raise
`evlet_config.version` like every override, and write audit rows (area `Workspaces`: Changed, Added,
Reset to the declared workspace, Removed, with the value before and after). They have their own
routes and are not part of `POST /api/_controls/overrides`, the Overrides page or Export as code.

**Who.** Admins, and desk roles with **Customize workspaces** on (Roles & permissions, `PATCH
/api/_controls/roles/<id>` `{"customize_workspaces": true}`). Only admins turn it on or off; admin
always has it and portal roles never do. It works like "Opens Controls" but is separate from it: a
role with only Customize workspaces reaches the workspace routes and nothing else in Controls, and
"Opens Controls" alone does not give it. The same hosts, allowed networks and two-step rules as
Controls apply, and a change asks for a fresh two-step code. Like the rest of Controls, the routes
stay hidden from everyone else: they answer 404. The one exception is a person who already opens
Controls but whose role lacks Customize workspaces. Controls is not hidden from them, so they get
403 with the reason. The browser learns whether to offer this from `customize_workspaces` in
`GET /api/_settings/me` ([Pages](settings.md#pages)), which uses the same check as the
routes.

| Route | Does |
|---|---|
| `GET /api/_controls/workspaces` | `{items, problems}`: each workspace with `key`, `label`, `source`, `app`, its saved `override`, `changed_by`, `changed_at`, and how it looks to this person without (`declared`) and with (`effective`) the override |
| `PUT /api/_controls/workspaces/<key>` | Save the override (it replaces the saved one). Answers the listing; 422 names each problem by path, such as `groups.0.items.2.shortcut` |
| `DELETE /api/_controls/workspaces/<key>` | Reset to the declared workspace, or remove a custom one |

The override of a declared or automatic workspace:

```json
{"label": "Sales desk", "icon": "handshake",
 "groups": [
   {"key": "deals", "label": "Pipeline", "items": [
     {"key": "model:deal:large_deals", "label": "Big deals"},
     {"key": "model:client"},
     {"key": "api:sales.quick_deal", "hidden": true},
     {"shortcut": {"model": "deal", "filters": {"docstate": "won"}, "label": "Won deals"}}]},
   {"key": "reports", "hidden": true},
   {"key": "later", "label": "Later", "items": [{"shortcut": {"url": "/docs", "label": "Docs"}}]}]}
```

- `label` and `icon` rename the workspace and change its icon.
- `groups` come first, in this order; declared groups the override doesn't list follow in their
  declared order. A group key the workspace doesn't have adds a group, which needs a label.
- In a group, the listed items come first, then its other declared items. An item listed in another
  group moves there. `hidden` hides a group or an item, `label` renames it.
- `{"key": ...}` names a declared item by its key; for an automatic workspace, any `model:<name>` or
  `report:<name>` of its app. `{"shortcut": {...}}` adds one with the arguments of `Shortcut`
  (`model`, `view`, `filters`, `label`, `report`, `api`, `url`), checked exactly like a declared
  one. Its key must not be one the workspace already has.
- A new workspace is `{"custom": true, "label": ..., "icon": ..., "groups": [...]}` under a new key
  (lowercase letters, digits and underscores). It holds shortcuts only and lists after the declared
  workspaces, by key.
- Sending `{}` for a declared workspace resets it.

Permission filtering runs after the override, so an override never widens access: a shortcut to a
model, report or endpoint a role can't use, or with filters on a field it can't read, stays hidden for
that role, and groups and workspaces left empty are hidden. A saved override that no longer
validates after an app update is left out (the workspace shows as declared) and listed in `problems`
and under Needs attention until it is fixed or reset.

