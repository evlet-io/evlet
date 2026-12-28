# The generated UI

The browser interface is built on Evlet's own UI framework, described in
[UI framework](../reference/ui-framework.md). Its code lives in `frontend/src/evlet/`. It has no
runtime dependencies. Sign-in lands on the person's start page or the first list the role
can open, and Docs stay reachable from the sidebar and the search palette. Every model the role can read
gets a list and a record view, built from `/api/schema`, record details and the list
routes, so a model-only application needs no frontend code.

## What this interface renders

- Sign-in and first-run setup (the first administrator account).
- Docs, with its topics, from the sidebar and the search palette. People who can open Controls
  (administrators), everyone on a development server (`evlet dev`, the Playground) and development builds see
  the developer guide (Build with Evlet, Getting started, Screens and routes, ...) followed by the Help topics.
  Everyone else sees Help only: **Help** (the lists of their workspace, each with its `Meta.description`),
  **Working with records** and **Keyboard shortcuts**; a developer topic's address opens Help for them.
  Docs is display only and holds no data, so this is not a permission check.
- A cold load after a visit that ended signed in (a per-browser hint, `evlet.signed-in`, that holds nothing
  about the person) asks for `/api/schema` and `/api/_settings/me` together with `/api/auth/session` and draws
  the shell's outline (sidebar, top bar, placeholder lines) instead of the blank "Connecting" splash. Without
  the hint only the session is asked for; a signed-out answer drops the hint.
- The shell: a top bar across the window with the Evlet brand at its left,
  then at its right the search button, whose palette opens the Explorer ([Shell, search and shortcuts](../reference/ui-shell.md#top-bar-search-and-explorer)),
  a history button for recent records, notifications and shortcuts; under it a light grey sidebar with the Workspace
  switcher at its top, then Home and the workspace's sections, parents and children ([Workspaces](../guides/workspaces.md#sidebar-and-workspaces)),
  beside a grey main area whose cards are white.
  Each page's breadcrumb is a small line above its title ([Breadcrumb](../reference/ui-shell.md#breadcrumb)). New records start from the New button
  on a model's list page or from the search palette.
- Generated model screens: lists, boards for models that name their State in `Meta.board` (`board = "docstate"`), record views (on their own
  page or in a side panel beside the list, `Meta.open_in`), new records, actions, moves (with their remarks), child tables, measures, related records and
  files.
- Reports ([Reports](../guides/reports.md)): filters, typed rows, totals, a chart, Export and Print at
  `/reports/<name>`, listed in the sidebar and in the Explorer. A text column that reads a Select field (its
  `source='model.field'`, or the report model's field of the same name) shows the choice's label, as the list
  does ("Draft", not "draft").
- Prompts ([Prompts and bound records](../guides/prompts.md)): the form an action (or an `@api` shortcut) opens, built from the
  record engine, calculated in the browser and submitted once through a ticket.
- Printing ([Print designs](../guides/printing.md)): Print in a record's More menu for roles that may print the
  model, when the server has the print extra. It opens a drawer with the server's PDF in the browser's
  own viewer, a choice of design, Download, and File a copy on records that keep attachments.

Tables keep per-person column choices. The Columns menu of a record's child tables and of a report
orders columns by dragging (or the keyboard), shows or hides them, and pins any number on the left:
columns above the menu's divider stay in place while the table scrolls sideways. A child table's Focus view keeps the record's header and its
save bar in view ([UI framework](../reference/ui-framework.md)).

A field declared `column=False` (a currency source, say) starts hidden in a child table's
Columns menu and is left out of a list's default columns; the form still shows it
([More field types](../reference/fields.md#more-field-types)).

Values the record fills itself (`derived=True`) show while the person edits: as soon as an edit
is committed (a field left, Enter, an option picked; never on each keystroke) the form asks the
server for a preview (`POST /api/_draft/{model}`) and shows what `derive()` set, without making
it an unsaved change. There is no pause to wait for. Formulas (`compute=`) show at once without
a request.

A Table the record fills itself (`derived=True`, [Derived values](../guides/derived-values.md))
is read only on the record page, in focus view and in the row editor, whatever the state: it reads
"Filled in by the record when it is saved." and a save never sends its rows. Its fields show read
only too, and it has no editing controls: no selection checkboxes, drag handles or Edit, only the row
number (ChildTable `derived`).

Model `Meta` options shape these screens: `list_fields`, `title_field`, `search_fields`,
`layout` (sections and blocks, see [record layouts](../guides/record-layouts.md)), `key_fields`, `cards`, `relations`, `measures`, `open_in`, `list_tabs`,
`list_tab`, `autosave`, `status`, `board`, `summary`, `side_blocks`, `panel`, `panel_summary`, `focus` and `duplicate`. See "What the model decides" in [UI framework](../reference/ui-framework.md).

## Links and details

Link inputs search the target model on the server and load choices in pages of 20. More
choices can be requested without downloading every record. Editing resolves the selected
record separately when it falls outside the current page. Lists fetch labels only for the
related ids on the page, in bounded batches. Labels use the target model's title.

A record view loads a fresh record and shows every visible field. A Link value opens the
related record. Delete asks for confirmation and keeps the backend's foreign-key
restrictions. An older page or record response never overwrites a newer navigation.

## A small application

```python
from evlet import DevApp, Model, Text, Boolean

class Note(Model):
    title = Text(required=True)
    done = Boolean(default=False)

app = DevApp(name="notes", models=[Note])
```

Run `uvicorn app:app --host 127.0.0.1 --port 8000 --reload`. Open
http://127.0.0.1:8000, create the first administrator, then sign in. Notes has a list
and a record view. Search, filters, sort and paging run through the model query API.
Role, field and record permissions stay on the server.

`DevApp` is a local convenience entry point. Its default database is `.data/notes.sqlite3`;
its default authentication allows initial setup and insecure cookies only on exact
loopback origins on port 8000. A deployed site must supply its database and explicit
`LocalAuth` configuration.

## No Python pages

There is no Python page API. Screens come from models and their `Meta` options. Browser
behaviour a model cannot declare goes in a [page of your own](../guides/custom-pages.md), and a
separate browser entry point is an app [frontend](routing.md#frontends).

## Metadata contract

`GET /api/schema` returns `version: 1` and `ui_version: 1`. Existing field names,
types, and validation properties remain available, with display properties,
default kinds, and view definitions added. `Registry.ui_schema()` returns this
contract. `Registry.schema()` remains the storage definition used by migrations;
UI configuration and defaults do not alter migration checksums or snapshots.

The renderer rejects unsupported schema/UI versions, field types, and unresolved
relationship targets before enabling writes. It renders labels and record text
as ordinary text. It does not execute code or HTML from metadata.

