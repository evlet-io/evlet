# UI framework

The browser interface Evlet ships is built on its own UI framework. `frontend/index.html` loads it,
`npm run build` bundles it and the Python package serves it. The code lives in
`frontend/src/evlet/`. It has no runtime dependencies.

Only the [model script API](../guides/model-scripts.md) and the [browser client](../guides/custom-pages.md) of
hand-written pages are public parts of `frontend/`; the rest
of this page describes how the interface is built and may change in any release
([API stability](api-stability.md#internal)).

| Module | What it does |
|---|---|
| `reactive.ts` | Cells, derives, effects, batching and ownership scopes |
| `dom.ts` | Templates, bindings, `when`, `match`, keyed `each`, `portal`, `mount` |
| `router.ts` | Typed route table over the History API, link handling, guards |
| `api.ts` | Fetch client for the Python routes: session, CSRF, ETags, typed errors |
| `model/record.ts` | Record store: a cell per field, row stores per Table, draft over saved values |
| `model/session.ts` | Calculation session: the finite-v1 engine bound to a record's cells |
| `model/changes.ts` | Save bodies and Table change sets |
| `model/format.ts` | AED money, DD-MM-YYYY dates, GST time |
| `model/finite.ts` | The finite-v1 evaluator, the browser twin of `evlet/calc.py` |
| `model/schema.ts` | Types for `GET /api/schema` |
| `ui/` | Components, their stylesheet and the Library page (see Components) |
| `richtext/` | The rich text editor: model, operations, HTML reading and writing, rendering, undo ([Rich text](ui-components.md#rich-text)) |

There is no virtual DOM. A template builds DOM once, and each dynamic value in it is bound
to one effect that updates one node, attribute or property.

## Reactive core

```ts
import { batch, cell, derive, effect, onCleanup, scope } from './evlet/reactive';

const qty = cell('2', { name: 'invoice.lines[3].qty' });
const rate = cell('12.50', { name: 'invoice.lines[3].rate' });
const net = derive(() => Number(qty.get()) * Number(rate.get()), { name: 'invoice.lines[3].net' });

const stop = scope(() => {
  effect(() => console.log('net is', net.get()));
  onCleanup(() => console.log('stopped'));
});

batch(() => { qty.set('3'); rate.set('10'); }); // the effect runs once, with both values
stop();                                         // effects and derives inside are disposed
```

- `cell(value, {name, equals})` holds a value. `get()` reads and subscribes, `peek()` reads
  without subscribing, `set()` writes. A write that is equal to the current value (by
  `Object.is`, or the `equals` you give) does nothing. `equals: false` always notifies.
- `derive(fn)` is cached and lazy: it computes when read, and again only after something it
  read really changed. Reading a derive in a stale part of the graph first brings its
  sources up to date in dependency order, so it never sees half of a change (glitch free)
  and runs at most once per change, including in diamonds.
- `effect(fn)` runs now and whenever what it read changes. Returning a function, or calling
  `onCleanup`, registers cleanup that runs before the next run and on disposal.
- `batch(fn)` defers effects until the outermost batch ends. A write outside a batch runs
  its effects at once.
- `untrack(fn)` reads without subscribing.
- `scope(fn, {name, onError})` owns everything created inside it and returns `dispose`.
  Disposal runs children newest first, then cleanups newest first, once. Effects created
  inside an effect belong to it and are disposed when it runs again.
- `getOwner()` and `runWithOwner()` attach work done after an `await` to the right scope.
- Ownership rules. An effect or derive created inside a scope or another effect belongs to
  it and is disposed with it. An effect created outside any scope lives until its returned
  stop function is called. A derive created outside any scope subscribes to its sources only
  while a derive or effect reads it; otherwise it remembers the versions it computed from and
  checks them when read, so nothing holds it alive. Effects and derives created in a scope
  that is already disposed never run or subscribe, and `onCleanup` there runs at once.
  A disposed derive keeps its last value; its readers run again.
- Errors are isolated. A throwing effect is reported to the nearest scope's `onError`, or
  to `setErrorHandler`, and the other effects still run. A throwing derive rethrows to its
  readers and recovers when its inputs change.
- An effect that writes a cell it read in the same run runs again until it settles. In
  development, writing a cell while a derive computes throws, naming both. Effects that keep
  re-triggering each other stop after 1,000 rounds; the error names them and goes to the
  nearest `onError`.
- `describe(node)` shows a node's name, value, sources and readers for debugging.

## DOM layer

```ts
import { each, html, mount, when } from './evlet/dom';

const LineRow = (line: () => Line) => html`
  <tr class:locked=${() => line().locked}>
    <td>${() => line().item}</td>
    <td class="num">${() => formatMoney(line().net)}</td>
    <td><button on:click=${() => remove(line())} aria-label="Remove line">Remove</button></td>
  </tr>`;

const dispose = mount(document.querySelector('#app')!, () => html`
  <table>
    <tbody>${each(lines, line => line.id, LineRow, { fallback: () => html`<tr><td>No lines yet. Add the first one.</td></tr>` })}</tbody>
  </table>
  ${when(() => lines.get().length > 20, () => html`<p>${() => lines.get().length} lines</p>`)}`);
```

- `html` templates are parsed once per call site and cloned for each use. `template(markup)`
  does the same for static markup.
- A value in a hole is reactive when it is a function, a cell or a derive; anything else is
  set once. Text goes through Text nodes and attributes through `setAttribute`. Data is never
  parsed as HTML.
- Attribute forms: `name=${v}` (removed when `null` or `false`), `class="row ${kind}"`
  (text around values), `class:name=${on}`, `style:width=${v}`, `prop:value=${v}` (keeps
  the written case), `on:click=${handler}` (removed with the scope) and `ref=${el => ...}`.
- URLs. Values for `href`, `src`, `action`, `formaction`, `xlink:href`, `poster`,
  `background`, `data`, `cite`, `codebase`, `longdesc` and `manifest`, as attributes or as
  `prop:` bindings, pass `safeUrl()`: http, https, mailto and tel URLs and relative or
  fragment URLs are kept; anything else becomes `about:blank`. The check first strips what the
  browser's URL parser ignores (leading and trailing control characters and spaces, tabs and
  newlines anywhere), so `java\tscript:` is caught. `srcset` and `ping` keep only their safe
  URLs.
- Refused when a template is compiled: values in `on...=` attributes (use `on:event`), in
  the `style` attribute (use `style:property=${v}`, which sets one property), in `srcdoc`,
  `innerHTML` and `outerHTML` (as attributes or `prop:`), in `<meta>` `content`, in SVG
  `<animate>` and `<set>` attributes, inside raw-text elements (`<textarea>`, `<title>`,
  `<style>`, `<script>`; bind a textarea with `prop:value=${v}`), in comments, and as tag or
  attribute names.
- Dynamic content always sits between two comment markers, so content added later inside it
  (a `when` inside a `when`, a list that grows) is replaced, moved and removed with it.
- `when(condition, yes, no)` switches only when the truthiness changes and disposes the old
  branch. `match(value, cases, fallback)` does the same per value.
- `each(list, key, render, {fallback})` keeps one row per key. Rows are reused, an item that
  changes for the same key updates the row in place (`render` gets accessors), removed rows
  are disposed, and reordering moves only the rows outside the longest run that kept its
  order. A row that renders one element is that element; any other row (several nodes, text,
  a `when`, an accessor) sits between markers and moves as a unit. A duplicate key is
  reported as an error and leaves the list as it was.
- `portal(target, render)` renders elsewhere (a modal on `document.body`) and removes the
  content with the scope.
- `listen(target, type, handler)` adds a listener that is removed with the scope.

## Router

```ts
import { createRouter } from './evlet/router';

const router = createRouter({ home: '/', list: '/m/:model', record: '/m/:model/:id' });
router.start();
router.href('record', { model: 'invoice', id: '42' }); // '/m/invoice/42'
effect(() => render(router.route.get()));             // {name, params, query, url} or null

router.confirmLeave(() => record.dirty.get(), () => confirmDialog('Discard your changes?'));
```

- Parameters are decoded on match and encoded in `href`. The parameter names are checked
  by TypeScript from the pattern. A parameter of only dots (`.`, `..`) is encoded twice,
  since URL parsers would otherwise treat it as a path step, so every value round-trips.
- Clicks on same-origin links that match a route are handled in the page. Links with a
  modifier key, `target`, `download` or `rel="external"`, and links to paths the table does
  not know (such as `/api/...`), stay ordinary links.
- `guard(fn)` can stop any navigation (sync or async). `confirmLeave` asks only while its
  condition is true and also asks before the tab closes. A navigation that changes only the
  query, such as a list's search or tab, stays on the page and never asks. A refused back or forward step
  returns to the page the user was on. The latest of two concurrent navigations wins.
- `router.signal` is aborted when the route changes. Pass `() => router.signal` to the API
  client so requests of the old page stop.

## API client

```ts
import { ConflictError, createClient, ValidationError } from './evlet/api';

const api = createClient({ signal: () => router.signal });
await api.session();                                   // learns the CSRF token
const { data, etag } = await api.get('order', 1);
await api.update('order', 1, { children: { lines: { update: [{ id: 2, qty: '3' }] } } }, etag);
```

- Writes send `X-Evlet-Request: 1` and `X-CSRF-Token`; the session cookie goes with every
  request. A 401 outside sign-in clears the token, calls `onSessionEnded` and dispatches the
  `evlet-session-ended` window event the current app listens for.
- Record writes take the ETag from the last read and send it as `If-Match`.
- Errors: `ValidationError` (422) with `fields` such as `{"lines.4.qty": "..."}`,
  `ConflictError` for 409, 412 and 428 (decided by the status alone, whatever the body),
  and `ApiError` with a `kind` (`network`, `aborted`,
  `auth`, `forbidden`, `not_found`, `limited`, `server`). `code` holds a leading machine
  code such as `SCHEMA_VERSION_MISMATCH`. `retryable` says whether trying again can help.
- Routes: `session`, `login`, `logout`, `schema`, `list`, `get`, `create`, `update`,
  `remove`, `lines` (`GET /api/{model}/{id}/lines/{table}[/{row id}/{table}...]`),
  `draft` (`POST /api/_draft/{model}`), `action` and `move`
  (`POST /api/{model}/{id}/moves/{key}`).
- `move()` sends the rule key, the record's ETag and the remark and asked values, if any.
  It answers with the record, its new `_moves` and `_actions`, and a new ETag. A move the record does not allow now is a 409
  `ConflictError` whose message gives the reason. Its tests replay responses recorded from
  the real routes, including moves, measures, related records and line pages
  (`scripts/generate_ui_framework_fixtures.py`).
- A request's own signal and the page signal are combined with `AbortSignal.any`, or with
  listeners that are removed when the request ends.

## Model runtime

```ts
import { RecordStore } from './evlet/model/record';

const record = new RecordStore({ api, schema, model: 'order' });
await record.open(1);                      // pages in every row, then attaches calculations
const qty = record.table('lines').rows.peek()[0].field('qty');
qty.set('3');                              // amount and total recalculate at once
record.field('total').value.get();         // exact decimal text, for example '305.00'
record.dirty.get();                        // true
await record.save();                       // the server's answer replaces the draft
```

- Each field has `value` (the draft), `server` (the saved value), `dirty`, `error`, `rules`
  (`applies`, `required`, `locked`), `result` (for calculated fields: ready, or pending or
  error with a code), `editable` and `meta` (label, type, scale, choices, `compute`,
  `initial` and the rule expressions from `/api/schema`). Numbers compare exactly, so
  `1.0` is not a change from `1.0000`.
- Each Table is a `Table` with `rows` (a cell of `Row` objects with a stable `key`),
  `add`, `remove`, `move`, `removed`, `total` and `partial`. Rows nest to any depth. Key
  lists by `row.key`: rows keep their objects (and DOM) across saves, including new rows,
  which are matched through the `_row_ids` the server returns.
- When the schema ships a calculation plan, a `FiniteDocument` session
  (`frontend/src/evlet/model/finite.ts`, the same evaluator as the server's fixtures)
  computes calculated fields, `initial` values and the field rules. Results flow into the
  cells; a lock is decided on the record as saved, as the server enforces it. The store
  supplies `today()` as the date in the server's zone (the schema's `timezone`, `Instance.timezone`, UTC by
  default; `calculationToday(zone)` in `model/record.ts`), so a preview picks the day the save does, or the
  person's day from an older server that sends no zone. It reads Link lookups (`customer.credit_days`)
  with `GET /api/{model}/{id}`, following multi-step paths. Until a lookup arrives, a saved
  result keeps its saved value.
- A detail embeds the first 100 rows of a Table. `open` pages in the rest through the lines
  endpoint before edits are allowed (`ready`). `open(id, {loadAll: false})` skips this for
  read-only views. If paging fails, `loadError` holds the (usually retryable) error, edits
  say why they are refused, and `loadAll()` tries again. A save or action that succeeded
  still returns true when reading its result back fails; `loadError` reports that. Of two
  overlapping `open` calls, the later one wins.
- Writes are refused, with the reason, for calculated, read-only, locked and not-applying
  fields. A value the user cleared on a new record is sent as `null`.
- New rows get keys that are unique in the record and never only digits (digit keys name
  saved rows): a requested `_key` is kept when it qualifies, otherwise `n1`, `n2`...
- A server answer that leaves a field out keeps that field's saved value.
- Lookups that fail (network, permission) leave their results pending and are tried again on
  the next edit; `reload()` reads them again.
- `save()` sends only changes for a saved record: changed fields, and each Table as
  `{create, update, delete, order}` (with `order` only when rows moved), nested for rows of
  rows. A new record sends everything with full row lists. A collection whose schema entry has
  `row_changes: false` (a `ChildTable` on a plain model) is always sent as a full list:
  saved rows as `{id, ...changed values}`, new rows without `_key`. A plan's hash goes along as
  `_calculation`. Conflicts land in `conflict`, field errors on their fields (by row id or
  `_key`, at any depth) and the rest in `formError`. `revert()` and `reload()` discard the
  draft. `runAction()` and `move()` require a clean record. `preview()` asks the server to
  evaluate the draft for plans it does not ship.
- A model with `derived=True` fields or Tables lists them in its schema as `derives` (only names the role can read).
  A change to the draft (a field set, a row added, removed or moved) happens only when an edit is
  committed, never on each keystroke, so `refreshDerived()` sends the draft to
  `POST /api/_draft/{model}` at once (the same route and permission checks as any preview) and shows
  what `derive()` set: derived fields, `"table.field"` values on rows (matched by id or `_key`) and the
  rows of a derived Table. Changes in the same turn of the event loop go as one request; at most one
  is in flight, and if the draft changed meanwhile it sends once more when that one returns. An answer
  the draft has moved past is dropped. Derived fields are never editable, never an unsaved change and
  never sent. A model without derived values never asks, and formulas the browser runs need no request.
- `formatMoney('25200')` is `AED 25,200.00` (exact, half up). Money and numbers take decimal
  strings or safe integers only; a JavaScript fraction or text that is not a plain decimal
  shows `Invalid amount`. `formatDate('2026-11-01')` is `01-11-2026`; impossible dates show
  `Invalid date`. `formatDateTime` shows GST (Asia/Dubai, UTC+4) whatever the browser's
  zone: a timestamp with `Z` or an offset is converted, one without a zone is taken as GST
  already. `todayDate()` is today in the person's time zone from Settings, the day date pickers and typed
  relative dates use (`todayIn(zone)` for another zone; `todayGst()` is `todayIn('Asia/Dubai')`).

## Screens

`frontend/src/evlet/app/` is a model-driven app: sign in, Docs, and a list and a record view for
every model the role can read. It needs no per-app frontend code. Everything it shows comes from
`/api/schema`, record details and the list routes, so a model-only application (a `models.py`)
gets all of its screens. The Python server serves it for every UI route. In development run
`npm run dev` and open http://127.0.0.1:5173 (the backend runs on the port in
`EVLET_BACKEND_PORT`, 8000 by default); `/evlet.html` there is the component Library, which is
not part of the build.

| Module | What it does |
|---|---|
| `app.ts` | Session, sign in and first-run setup, the shell and the route table |
| `shell.ts` | Top bar across the window (the Evlet brand, a pipe, the Workspace switcher; on the right search, history, notifications), the breadcrumb line pages place above their title (`ctx.crumbBar()`), sidebar under it (the workspace's sections and shortcuts, Library in development, the account and the theme button), keyboard |
| `nav-icons.ts` | The navigation icons ([Navigation icons](../guides/workspaces.md#navigation-icons)): one icon per shortcut kind, per shell element and per Explorer view |
| `workspaces.ts` | `workspaceNav(schema, links, fallback)`: the sidebar's workspaces, sections and shortcuts from the schema's `workspaces` (the per-app fallback for an older server), `listQuery`, `activeShortcut(nav, path, prefer)`, `replaceWorkspaces` after a save, `customizeAccess` for the switcher's Customize button, and the app each model and report belongs to |
| `workspace-editor.ts` | The workspace editor ([Customizing workspaces](../guides/workspaces.md#customizing-workspaces)) over the Controls workspace routes |
| `explorer.ts` | The Explorer ([Explorer](ui-shell.md#explorer)): Reports, Ledger reports (when there are any), Data and Dashboards at `/?explorer=<view>`, and `openExplorer` on the last view used |
| `recents.ts` | The history button on the right of the top bar, left of notifications: this session's recent records, newest first, with the model and when each was opened |
| `docs.ts` | The Docs landing page after sign-in |
| `list-page.ts` | List page and board per model |
| `record-page.ts` | Record (doc) view and new records; moves and actions open their forms through `prompts.ts` |
| `prompts.ts` | Prompts ([Prompts and bound records](../guides/prompts.md)): the prompt modal on the record engine, `openService()` and `follow()` for outcomes |
| `report-page.ts` | Reports ([Reports](../guides/reports.md)): the index, one report's filters, rows, totals, chart, Export and Print |
| `palette.ts` | Command palette (Cmd or Ctrl K), with the Explorer button at the end of its field |
| `client.ts` | The API client plus the routes the screens use, and the last detail per record |
| `meta.ts` | What the screens read from the schema, with the optional keys, and the reports a role may run |
| `account.ts` | The signed-in person's settings every page needs: loading and applying them, the theme choice, the account menu's password dialog and the two-step steps sign-in shares |
| `settings.ts` | Settings: the personal pages, each app's settings and the settings search |
| `chunks.ts` | The screens the first page does not need, loaded as their own chunks on first use: Docs, Eva, Reports, Settings and the workspace editor. The desk fetches them while the browser is idle after sign-in, so they open at once and the service worker keeps them for offline use; until a chunk arrives its page shows a loading line |
| `prefs.ts` | Per-user preferences |
| `config.ts` | Reads the runtime config block the server puts in every page |

Every page the server serves carries one non-executable block in `<head>`:
`<script id="evlet-config" type="application/json">{"frontend":"evlet.desk","base":"/app","api":"/api",...,"theme":"dark"}</script>`.
The router reads `base` (where the model screens are mounted) and `docs` from it, and the API
client sends `/api/...` paths to `api`, so the same build runs under any mount path. Nothing
in the app hardcodes `/app` or a host; a page without the block (the Vite server) uses the desk
values.

Routes are the paths the Python server serves (`evlet/ui/routes.py`): `/docs` and
`/docs/:topic`, `/app/:model` (list), `/app/:model/new` (a new record; field values in the query
fill it, `?customer=4`), `/app/:model/:id` (a record) and the older
`/app/:model/:id/view`, which opens the record. A list with a record in its side panel keeps
it in `?open=` (the id, or `new`). `/reports` and `/reports/:report` are reports
([Reports](../guides/reports.md)); `/controls` loads Controls as its own chunk (`frontend/src/evlet/controls/`,
see [Controls](../guides/controls.md)); any other address opens Docs. The earlier
development paths `/ui/...` and `/m/:model` are gone. A list keeps its search, sort, page, view, tab and filters in the query, so
a link opens the same list. Without `?tab=` it opens on the model's default tab (`Meta.list_tab`); choosing
another, All included, puts it in the query. A record with unsaved changes asks before the page changes or the
tab closes. Signing in keeps the address the user opened.

### Side panel

A list opens a record on its own page or in a side panel beside it. `Meta.open_in = "panel"`
sets the app's default and the Controls list view ("Open records in") changes it for an
instance; the instance's setting wins. There is no per-person choice in the list. It is a layout
setting, not a permission. The record panel and the docked filter panel are never open together:
opening a record closes the filters (they stay applied), Filter closes the record (asking about
unsaved changes), and closing a record that closed the filters opens them again. A link with
`?open=` opens the panel whatever the setting, and Ctrl or Cmd click on a title opens the full
page in a new browser tab.

- The list narrows: it keeps the title (with the document number under it when the title is
  something else), the State and the first amount, and hides the measures and the bulk bar. When
  the list is narrower than 460 px each record takes two lines. The open row is current
  (`aria-current`) and stays in view.
- Up and Down move along the list and the panel follows; switching rows replaces the history
  entry, so Back closes the panel. Escape and the close button close it and return focus to the
  row. The divider resizes the panel, and the width is kept per list.
- The panel is the record page's own view (`RecordView`, with `DocFrame`'s panel variant), not a copy: the same
  title row, banners, compact card, side column and record footer, less what `Meta.panel` hides. The frame is
  responsive to its own width, so a panel of the default width has one column and its side column (Files, or
  Attachments and Activity) opens as a drawer from a button at the end of the panel's top line, and a wide panel
  shows it beside the main column, as the page does.
  The header keeps the split move button and one outline button and puts the rest in More; key facts are the
  subtitle; "more information" rows open and close with the same saved state as the record page
  (`form.<model>.open`, by title; [collapsible sections](../guides/record-layouts.md#collapsible-sections)); child tables are the
  same ChildTable grids; the save bar is pinned to the bottom of the panel.
- Unsaved changes follow the record page: another row, Close, Escape, Back or leaving the list asks
  (`confirmLeave` with `stays`). Expand opens the record page with the same record store, so unsaved
  edits come along without a prompt.
- New opens `?open=new`; values in the link fill the new record as on `/app/:model/new`. Create
  shows the new record in the panel and its row in the list. Prompts, moves and actions work as on
  the page; a saved or moved record updates its row.
- When the content area is narrower than 900 px the panel covers the list with a back link
  (`Invoices`), and on phones it takes the screen.
- The panel shows only what the model lets it: the schema's `panel` lists hidden `sections`,
  `fields`, `tabs` and `blocks` (`summary`, `files`, `info`), and `order`, the order `Meta.panel`
  names tabs and blocks in (`panelView` in `app/meta.ts`). Details shows while anything in it does.
  A required field that is empty on a new record always shows. When anything is hidden, Details
  ends with "Some parts of this invoice show only on the full page" (the model label) and an Open full page link. The
  full page ignores `panel` ([What a side panel shows](ui-record-page.md#what-a-side-panel-shows)).

### What the model decides

| Model | Screen |
|---|---|
| Fields the role can read | The only fields shown anywhere; the rest are absent, not hidden |
| `permissions.create`, `update`, `delete` | New buttons and menu entries, editing in place, bulk Delete and the record's Delete. Every screen asks `can(model, verb)` (`model/schema.ts`): never on `Meta.api = "read"`, and an absent permission means no. Display only; the server checks every write |
| `Meta.list_fields` | List columns (up to eight, without `id`); without it the first eight visible fields that are not `column=False` |
| `column=False` on a field | Out of the list's default columns and the Table grid's default columns (it starts hidden in the Columns menu, and Reset columns hides it again); still on the form and the row editor, and still read for each row, for example as a currency source |
| `Meta.title_field` | The record title (edited in place) and the pinned first list column |
| `Meta.search_fields` | The list search box; Link dropdowns, record pickers and the palette search the title and these fields fuzzily, ranked ([Search and Link options](../guides/search-and-link-options.md)) |
| `Meta.option`, `Link(option=)` | Each Link option's title and the muted subtext line below it, built on the server |
| `Meta.layout` | The record page in two zones, from `record_layout` in the schema: every block marked `main` (`Main` groups of fields, a titled one under a small heading, and `Main` Tables) drawn open first, in order, never collapsing; then every other block (sections, `TableSection`s, Related lists, Html and charts) as "more information" rows that start closed. Without a main block the first section is the main zone. Readable fields the layout leaves out follow under Other, and Tables it leaves out after it; the row editor follows the same rules over the row model's layout ([Record layouts](../guides/record-layouts.md)) |
| `Meta.open_in` | `"page"` (default) opens a record from the list on its own page; `"panel"` opens it in a side panel beside the narrowed list. The Controls list view and the person's layout menu can change it (see [Side panel](#side-panel)) |
| `Meta.list_tabs`, `Meta.list_tab` | The list's tabs: All and one per value of a State, Select or Link field (the State without `list_tabs`, none with `list_tabs = None`), with counts from `GET /api/{model}/list_tabs`, and the tab the list opens on (`"all"` by default). A Link shows its 8 most used values, labelled by title ([List tabs](../guides/lists.md#list-tabs)) |
| `Meta.board` | Names the model's State field, such as `"stage"`, to offer a List and Board switch on its list; the board has one column per state. Without it the list has no board, and `?view=board` opens the table. Any other field fails registration |
| `Meta.autosave` | `True` (default): leaving a record with unsaved edits keeps them for later instead of asking to discard them; `False` keeps the leave prompt ([Unsaved changes](ui-record-page.md#unsaved-changes)) |
| `Table(...)` | Its own block, never a field: in the main zone (`Main('lines')`, or every Table of a model without `Meta.layout`) or as a row of more information (`TableSection`), always with its title bar, total line and totals (ChildTable, paging in over 100 rows) |
| `compute=`, `initial=`, `applies_when`, `required_when`, `locked_when` | Calculated hints with the rule, initial-value hints, hidden, required and locked fields with the reason |
| `@action` (arguments or `inputs`) | Header buttons; an action with inputs opens the prompt the server answers for them, and a move's remark and asked fields open in the same modal (`openForm`). An action that returns a Prompt opens it; an `Outcome` is followed (a toast, a record, a new record to review) |
| `Prompt` ([Prompts and bound records](../guides/prompts.md)) | A modal built from the record engine when an action or an `@api` shortcut returns it; it calculates in the browser and submits through its ticket. `Outcome(new=...)` opens New filled in, with a note |
| `State` with rules | List tabs per state unless `Meta.list_tabs` names another field (counts from `GET /api/{model}/list_tabs`), a board when `Meta.board` names the State, a header status badge (`show="badge"`, the default) or the stage bar (`show="bar"`) or neither (`show="none"`), move buttons; the badge and the bar offer only the moves this person may take now (`allowed` in `_moves`), the rest are plain text; blocked moves stay visible and say why (`_moves`). With a state tab chosen, the board shows that one column; tabs by another field narrow the cards and keep every column. A board move offers Undo only when a declared move leads back for this role; a move that asks for values is made from the record, whose dialog asks for them |
| Locked steps, `versioned=False` | Lock banner; only the declared fields stay editable; lines lock |
| A rule with `remark` | The move dialog asks for the remark, required when `_moves` says so |
| `Sequence` | The number in mono as the title; "Number assigned on ..." until then |
| `Meta.measures` | Model-level measures as stat cards over the list (following its filters and search), board column counts and totals of the first declared sum measure (from the aggregate route, with the measure's `where`, as exact amounts); per-record measures in the record's summary strip |
| `Meta.status`, `Select(colors=...)` | A status badge in the record header and the same badge in the list column; never a button unless it is the State with moves to offer |
| `Meta.key_fields` | The header's subtitle (the first two with a value); the fields themselves show in the form. Never the summary strip |
| `Meta.cards`, `Main`, `Section(description=...)`, `TableSection` | The compact record page: key cards, the main zone, collapsible "more information" rows ([Compact record page](../guides/record-layouts.md#compact-record-page)) |
| Calculated fields, per-record measures | The summary strip, at most four: calculated values the header facts don't show, then per-record measures. No strip when nothing is left; `Meta.summary = False` turns it off |
| `Meta.relations` | The Related section after "more information", always open: a badge per relation with its count (one read counts them all). A badge opens a dialog of that relation's records: search, twenty a page with a pager, Go to list for the filtered list, and New with the Link filled in ([Lists](../guides/lists.md)) |
| `Meta.side_blocks` | `files` keeps the attachments in the side column (without it they go); `related` keeps the automatic Related section when the layout lists related records itself. `key_fields` and `info` are accepted and change nothing |
| `panel=False` on a field, `Section` or `Table`; `Meta.panel_summary = False`; `Meta.panel` | What a record opened in a list's side panel leaves out, or (`Meta.panel`) the only parts it keeps, in order. The schema carries `panel` only when something is hidden; the full page ignores it ([Side panel](#side-panel)) |
| `copy=False` on a field or `Table`; `Meta.duplicate = False` | What a record's Duplicate leaves out of the new record, or (`Meta.duplicate`) no Duplicate action at all. Duplicate shows only with `permissions.create`; the schema carries `copy` and `duplicate` only when off ([Duplicate](ui-record-page.md#duplicate)) |
| `attachments` | The Attachments block of the side column, with upload and a remove button on each file (asks first) for roles that can update while the record is not locked |
| Activity | Activity in the side column: entries by day with actors named from the page's `users` (the engine as "The system") and a RelativeTime each, field changes old and new, Table rows counted, moves, numbers, files, messages, calls and follow ups with their due date, assignee and done state; entries marked `partial` say some details are hidden. The note box shows only when the schema's `activity.kinds` lets the role post a note |
| Every record (`_audit`) | Created and Modified in the record footer, as relative times with who ([Relative times](ui-components.md#relative-times)), with the record ID and Copy link. More has Copy record ID and Copy link |
| Title, name and State | Shown in the header, so a saved record's Details form leaves them out: the title is edited in place in the header, the State by its badge or bar. A field the header shows but can't edit (a name typed by hand, a State with `show="none"`) stays in the form. A new record's form keeps them all |

A section appears only when the schema or the detail carries its key. The screen tests replay
these keys as the engine sends them, recorded from an invoice with a State, a Sequence, release postings,
measures, key fields, relations, files and an activity (engine and user entries, follow ups, and a
viewer's view of them). The files of a
locked record cannot change, so the upload control hides while `_locked` is true. Every response
is recorded by `scripts/generate_ui_framework_fixtures.py`; none is written by hand.

Model icons and accents come from the model name (invoice: receipt, blue; contact: people,
violet), since the schema has no presentation keys. Until apps declare workspaces, models with a State
or a Table are listed in the Documents section of their app's workspace, the others in Records
([Sidebar and workspaces](../guides/workspaces.md#sidebar-and-workspaces)).

Appearance, region, start page and sidebar counts are the person's Settings, kept on the server
([Settings](../guides/settings.md)), and so is the theme ([Themes](ui-components.md#themes)). Layout preferences (sidebar, list column
widths, child table columns, quick access, how each list opens records, the side panel's width,
which form sections a person opened or closed, the chosen workspace and its closed sidebar sections) are kept in browser storage under `evlet.<username>.`.
They never hold record data: recent records and recent searches stay in memory for the signed-in
session and go on sign-out. Each recent record keeps when it was last opened; the history button beside
the notification bell lists them with the relative time and the exact time on hover. The account area is at the
bottom of the sidebar; the top bar keeps recent records, search and notifications.

Signing out ends the local session only after the server confirms it (or answers that the
session had already ended). If the request fails, the user stays signed in and a dialog says so,
with Try again.

A create link (`/app/{model}/new?field=value`) fills only fields the form shows and the role can
write: hidden, read-only (including fields the role cannot write), calculated, State and
Sequence fields are ignored.

Bulk moves and deletes read each record first and act only when the values the list showed
(its columns and State) are unchanged; records that changed since the list loaded are left as
they are and counted in the result. They send four requests at a time, show progress, and stop
when the user leaves the page.

## Tests and benchmarks

The tests in `frontend/src/evlet/tests/` run in jsdom with `npm test`. API and record store
tests replay responses recorded from the real ASGI routes in `api-fixture.json`, and the
screen tests also those in `screens-fixture.json` (regenerate both with
`.venv/bin/python -m scripts.generate_ui_framework_fixtures` and review the
diff; `tests/web/test_recorded_contracts.py` records both again and compares). The finite engine and the
record store replay the shared finite-v1 scenarios (`finite-fixtures.json`).
`npm run bench:ui` measures the budgets; see "UI framework" in
[Performance and limits](../operations/performance.md).

## Limits

- Home, accounts, form dialogs, the layout control and Doc
  layout page are not built.
- Bulk moves and deletes read each record first, one request per record.
- The board loads the first 100 records of the filter. Column counts and totals come from the
  server; the aggregate route has no search, so while searching columns count the loaded cards
  and show no totals.
- Reference fields are read only until the schema lists the models they may point to.
- State metadata (`record.state`) is read when the schema sends it.
- Lookups that a role cannot read stay pending; their saved results keep showing.

