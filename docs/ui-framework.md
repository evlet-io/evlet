# Evlet UI framework

Status: the browser interface Evlet ships (phases `ui-final/01-core` to `ui-final/03-screens`
and `ui-final/05-remove-solid` of [handoff-plan.md](internal/handoff-plan.md)). `frontend/index.html` loads it,
`npm run build` bundles it and the Python package serves it. The code lives in
`frontend/src/evlet/`. It has no runtime dependencies; SolidJS and the Vue harness are gone.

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
| `richtext/` | The rich text editor: model, operations, HTML reading and writing, rendering, undo ([Rich text](#rich-text)) |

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

## Components

Controls panels and personal Settings draw a setting row with `SettingRow({ drafts?, id?, title, text?, control })`
from `ui/settings-helpers.ts`: title and text on the left, the control on the right, and with drafts the Changed
tag, the reset button and the server's error for that draft id. `settingKit(drafts, id)` gives a panel its
`row`, `mark` and `error` over one id scheme.

`frontend/src/evlet/ui/` holds the component library of the approved design
([ui-design/README.md](ui-design/README.md)). Every component is a plain function that returns
DOM built with `html` and bound to cells. Properties are plain values, accessors or cells; a
plain value is set once, a reactive one updates only the node bound to it. Import
`ui/styles.css` once per page: it carries the design tokens for both themes and the mockup's
class names.

The fonts are bundled, so pages load nothing from another host and the CSP stays
`default-src 'self'`. The UI font is IBM Plex Sans: `frontend/fonts` holds its regular 400, 500, 600
and 700 and italic 400, in the Latin and Latin Extended subsets (`ibm-plex-sans-<subset>-<weight>-<style>.woff2`,
200,292 bytes in all), copied from the `@fontsource/ibm-plex-sans` 5.2.8 package (IBM's
[IBM/plex](https://github.com/IBM/plex) release; the package is not a dependency), and JetBrains Mono
2.304 (`JetBrainsMono-Regular.woff2` and `-Medium.woff2`) from the official `JetBrains/JetBrainsMono`
release, with their SIL Open Font License 1.1 files beside them (`IBMPlexSans-OFL.txt`,
`JetBrainsMono-OFL.txt`). Each subset's `@font-face` names its `unicode-range`, so the Latin Extended
file and the italic download only when the page shows those characters or italic text. The styles'
in-between weights (450, 550, 650) take the nearest face the browser picks (500, 600, 700). The build
copies the files to `/assets` with a content hash and the licences beside them; the server sends them
as `font/woff2`. `font-display: swap` shows the system fonts (`system-ui`, `ui-monospace` and the rest
of the stack) until they load.

The Evlet logo is the evlet.io artwork as the site serves it, in `frontend/public/assets`:
`evlet-logo-primary.svg` (the horizontal logo), `evlet-icon-blue.svg` (the folded leaf mark, also
the favicon) and `evlet-logo-white.svg`, the primary logo with its wordmark filled white for dark
themes (the site publishes no dark variant; only the fill changes). `Lockup()` and `Logo()` in
`app/login.ts` place them in the sidebar, sign-in and Controls; the collapsed sidebar shows the
mark only.

| Module | Components |
|---|---|
| `base.ts` | Icon, IconTile, Button, IconButton, LinkButton, AddChip, Checkbox, Switch, SegmentedControl, Key, Chip, CountBadge, StatusPill, Avatar, RecordMark, Divider, ProgressBar, ScoreBars, EmptyState, InfoNote, StateBanner, StatCard (also exported as Stat), Sparkline, SummaryStrip, FilterChip, SearchInput, QuickAddInput |
| `tooltip.ts` | `tooltip(element, text)`: one page-wide tooltip on hover and focus, never on touch |
| `layers.ts` | `openPopover`, `Menu`, `MenuButton`, `SplitButton` (a main button with a chevron for the alternatives), `openModal`, `openDrawer`, `toast` (with Undo), `copyText`, `DialogFooter`, `primaryAction(panel)`: the footer's main action, which a dialog without a field focuses and Mod+S presses; the arrow keys move between footer actions and Mod+Shift+D cancels |
| `shortcuts.ts` | `isMac`, `keyMatches(event, 'Mod+S')`, `formatKeys(combo)` (⌘S or Ctrl+S), `withShortcut(label, combo)` for tooltips, `ariaKeys(combo)` for `aria-keyshortcuts`, `isTyping`, `commitTyped`, `commitWithin(host, commit)` for a control that commits by hand ([keyboard shortcuts](ui.md#keyboard-shortcuts)) |
| `../app/shortcuts.ts` | `useShortcuts({ root, inner, area, actions, help })`: a screen binds Save, Delete, New and Duplicate; one document listener runs the action of the screen holding the focus. `openShortcutSheet(everywhere)` is the ? sheet |
| `../app/duplicate.ts` | `duplicateOf(model, row, from)`: what More > Duplicate copies of a saved record (writable, visible, stored fields and every table's rows without ids; not the name, number, State, calculated or unique fields, nor fields and tables with `copy: false`); `duplicateAllowed(model)` reads `duplicate: false`; `holdDuplicate` and `takeDuplicate` hand it in memory to the next new record of the model ([Duplicate](ui.md#duplicate)) |
| `fields.ts`, `kinds.ts` | BaseField and one component per field type (RichTextField and RichTextView for rich text), `FieldControl`, `displayValue`, `localField`, Link search, the Select control, `currencyFor` and `currencyIn` |
| `pickers.ts` | Dropdown, ChoiceList, Calendar, Stepper, TimeSteppers, DatePanel, DateTimePanel, TimePanel, DurationPanel, DateRangePanel, `rangePresets`, `rangeText` |
| `inline.ts` | InlineValue, KeyValueList, FormSection |
| `autofocus.ts` | `initialFocusField`, `layoutFocusOrder`, `autofocusForm` ([focus on new forms](ui.md#focus-on-new-forms)) |
| `fold.ts` | FoldSection, Folds, `foldSummary`, `revealField`, `revealFirstError` ([collapsible sections](ui.md#collapsible-sections)), `flowGrid` (rows or columns) |
| `draglist.ts` | `dragList(root, { kind, move, label, zoneLabel })`: reorder by mouse, touch or keyboard, with announcements |
| `table.ts` | DataTable and the column, resize and virtual-window helpers |
| `childtable.ts` | ChildTable over a record store `Table` |
| `split.ts` | SplitView: a main area and a resizable side panel |
| `doc.ts` | DocFrame (page or panel variant, responsive to its own width: DOC_NARROW, docWidthClasses; `narrowWhen` adds a media query under which it is narrow anyway), DocHeader, MoveButton, StatusBadge, StatusFlow, Tabs, TabPanel, SideBlock, LockBanner |
| `list.ts` | PageHeader, Toolbar, Filters, ListSummary, BulkBar, Board, BoardCard |
| `theme.ts` | `applyTheme`, `resolveTheme`, `systemScheme`, `currentTheme`, `THEMES`, `isTheme` ([Themes](#themes)) |
| `time.ts` | `RelativeTime`, `relativeTime`, `exactTime`, `zoneLabel`, `RELATIVE_STEPS`, `minuteClock` ([Relative times](#relative-times)) |
| `../app/filters.ts` | The list filter builder: filterBuilder, FilterPanel, FilterChips, filterFields, conditionsFor, encode, decode, compact |
| `library.ts` | The Library page; open `/evlet.html` on the dev server (`npm run dev`) |

Fields bind to the record store's field cells: the value, `error`, the `applies`, `required`
and `locked` rules, and `result` for calculated fields. A field explains the model in place:
a lock hint says why ("Locked when Stage is won"), a calculated value shows its rule
(`ƒ calculated`, "= round(qty * rate, 2)"), an initial value says where it came from
("from product") until the user edits it. Typed text is parsed per type (DD-MM-YYYY dates,
GST date-times, exact decimals, `1h 30m` durations) and a wrong value stays in the input with
a message that says how to fix it. `localField()` makes the same cells for forms that are not
records, such as small forms that are not records.

### Rich text

A `RichText` field (`type: "richtext"` in the schema) edits in `RichTextEditor`
(`frontend/src/evlet/richtext/editor.ts`), Evlet's own editor with no dependencies. The design is in
[internal/rich-text.md](internal/rich-text.md).

```ts
import { RichTextEditor } from './evlet/richtext/editor';

const brief = cell<string | null>('<p>Fit out the <strong>Dubai</strong> office.</p>');
const editor = RichTextEditor({ value: () => brief.get(), onChange: html => brief.set(html), label: 'Brief', maxLength: 20000 });
document.body.append(editor.element);
```

- The document is a flat list of blocks (paragraph, heading 2 and 3, bulleted, numbered and check
  list items nested up to three levels, quote, code block, divider) with marks (bold, italic,
  underline, strike, inline code) and links (http, https, mailto) on its text. `onChange` gets the
  canonical HTML, the same the server stores, or null for an empty document.
- The surface is `contenteditable` with `role="textbox"` and `aria-multiline`, but the browser never
  edits it on its own: each `beforeinput` is cancelled and applied to the model, which renders.
  During IME composition, and for the input phone keyboards send without letting it be cancelled,
  the browser edits the text node and the editor reads the changed block back, keeping its marks.
  Spellcheck and autocorrect replacements arrive as `insertReplacementText` or through that path.
- Undo and redo are the editor's own: a burst of typing (until a pause of a second, a new word, a
  caret move or another kind of change) is one step, up to 200 steps.
- Keys: Ctrl or Cmd with B, I, U (marks) and K (link), Shift+Ctrl+7 numbered and Shift+Ctrl+8
  bulleted list, Ctrl+Z and Ctrl+Shift+Z or Ctrl+Y. Tab and Shift+Tab indent inside lists only;
  elsewhere Tab leaves the editor. Ctrl or Cmd Enter is left to the form (an InlineValue saves).
  Typing `# `, `## `, `### `, `- `, `1. `, `> `, `[] `, `[x] `, three backticks or `---` at the
  start of a paragraph formats it, and text between backticks becomes inline code; Backspace or
  Undo right after gives the typed characters back.
- Paste keeps the schema only: Word and Outlook (list paragraphs become lists), Google Docs (its
  bold wrapper is ignored, styled spans become marks, `aria-level` nests lists) and web pages.
  Styles, classes, scripts, frames, images and unsafe links never survive. Plain text keeps
  paragraphs and lines, and web addresses become links. A web address pasted over selected text
  links it. Copy writes canonical HTML and plain text.
- `toolbar: 'compact'` shows a slim row instead of the full toolbar: bold, italic, bulleted list,
  link and, when the editor has `mentions`, Mention (it types `@` and opens the people picker). The
  default is `'full'`. Keys and typed shortcuts work either way. The activity composer in a compact
  record's side column uses it (`NoteComposer({ toolbar: 'compact' })`).
- The toolbar is one Tab stop (arrow keys, Home and End move; disabled buttons are skipped) and
  shows what is on with `aria-pressed`. On desktop a small toolbar floats over selected text; on a
  phone the toolbar sits above the on-screen keyboard. Formatting changes are announced in a polite
  live region ("Bold on", "Bulleted list").
- `RichTextView(html)` (`ui/fields.ts`) shows stored rich text read only, with nested lists and real
  links. Stored HTML is parsed with `DOMParser` and rebuilt from the model, never assigned as markup.
- The server is the security boundary: it sanitises every write ([model-engine.md](model-engine.md)).
- Images (`images: ImageSource`, given by fields on a record through `recordImages()` in
  `richtext/images.ts`): the Image button, a pasted or dropped image file, or an image copied from
  another record's text go in at the caret as a placeholder with a progress bar. The browser
  refuses SVG and anything but PNG, JPEG, GIF and WebP, shrinks the image to 2,000 px on the long side
  and re-encodes it (WebP when it can, else JPEG, or PNG to keep transparency; a GIF that fits is
  kept, so it stays animated), then uploads it to the record, or to the person's holding area before
  the record is saved. Only the attachment id is stored. Each image has tools for small, medium and
  full width, alt text and caption, and remove. Copy marks images with their record, so a paste into
  the same record keeps the reference and a paste into another record uploads the image again. An
  image that can no longer be loaded says so. Undo after an upload brings back the image itself.

### Relative times

`RelativeTime({ at, exact?, onToggle?, className? })` shows a moment as words relative to now, in a
`<time datetime="...">` element. Hover or keyboard focus shows the exact time in a tooltip, in the
person's date format and zone: `04-11-2026 14:05 GST` (GST unless they chose another zone in
Settings). Its accessible name holds both forms.

| Time since | Words |
|---|---|
| under 1 minute | just now |
| under 1 hour | 1 minute ago, 2 minutes ago ... |
| under 24 hours | 1 hour ago, 2 hours ago ... |
| under 7 days | yesterday (24 to 48 hours), 2 days ago ... |
| under 5 weeks | last week (7 to 13 days), 2 weeks ago ... |
| 5 weeks or more | the date, such as 30-09-2026 |

The thresholds live in one list, `RELATIVE_STEPS`, and the words come from `Intl.RelativeTimeFormat`
with no library. A time slightly in the future (another clock) reads "just now".

All RelativeTimes on a page share one minute clock (`minuteClock()`): one timer while any is shown,
none while the tab is hidden, and a catch-up the moment it shows again, so "just now" becomes "1 minute
ago" by itself. With `exact` the element shows the exact time and the tooltip the words; with
`onToggle` it is a button (`aria-pressed`) that switches them.

The record page's footer (`RecordFooter` in `app/record-page.ts`, under the form) shows **Created** and
**Modified**, the record ID with a copy button, and a Copy link button that copies the record's own address;
nothing else. More has Copy link and Copy record ID too. It shows the times from the detail's
`_audit` ([model-engine.md](model-engine.md#record-times)): `Aslam · 2 hours ago`. Clicking a
time switches every time in the footer between relative and exact, remembered per person
(`prefs.exactTimes`). Who is the person's display name, a link to Controls Users for people who may
open Controls and plain text otherwise; it is absent for engine writes and for portal roles. The
Activity's entry times use RelativeTime too, without the toggle.

### Typing dates and times

Date, date-time, time and duration inputs read typed text the forgiving way Frappe does, through
one pure module, `ui/dateparse.ts` (`parseDay`, `parseClock`, `parseDayTime`, `parseLength`). The
text is read on blur and on Enter, and the input then shows the value in the person's format at
once. Text that can't be read, or names a day that doesn't exist (31-02), changes nothing: the
field keeps its value and the input shows it again. The field's error says what was typed,
"Couldn't read 1.62 as a duration", and goes with the next edit. Nothing is guessed.

These forms are a browser convenience only. The API takes the stored forms and nothing else:
`YYYY-MM-DD` dates, ISO date-times with a time zone, `HH:MM` or `HH:MM:SS` times, and ISO 8601
durations (`PT1H30M`) or whole seconds. Anything else sent to it directly (`2027-02-31`, `120627`,
`25:00`, `9am`, `1.62`, `1.5`, `1h 30m`) is a validation error, never coerced.

| Typed (day first) | Reads as (today 02-11-2026) |
| --- | --- |
| `12062027`, `120627`, `12/06/27`, `12-06-2027`, `12.06.2027`, `12 06 2027`, `12 Jun 2027` | 12-06-2027 |
| `1/6/27` | 01-06-2027 |
| `1206`, `12/06` | 12-06-2026 (this year) |
| `12` | 12-11-2026 (this month) |
| `today` or `t`, `tomorrow`, `yesterday`, `+3`, `-3` | days from today |
| `2027-06-12` | always year first |

The order of day, month and year follows the person's date format in Settings (Appearance &
region): `MM/dd/yyyy` reads month first (`061227` is 12 June), `yyyy-MM-dd` reads year first,
and the other formats day first. No separate setting is needed. A two-digit year is the year
ending in those digits that is nearest this year: up to 50 years ahead, otherwise in the past
(in 2026, `76` is 2076 and `77` is 1977).

Times: `1235` is 12:35, `120627` 12:06:27, `935` 09:35, `9` 09:00; `12:35`, `12.35`, `9am`,
`12.35pm`, `12:35 pm`, `2:05 p.m.`. `12am` is 00:00 and `12pm` 12:00. Minutes always have two
digits, so `9.5` is refused rather than guessed. A date-time is a date, then a time after a space,
a comma or `T` (`120627 1235`, `12/06/27 9am`, `today 14:30`); a date alone is midnight.
Durations:

- A whole number without a unit is minutes: `90` is 1h 30m.
- `h:mm` or `h:mm:ss` is hours, minutes and seconds, with a colon or a dot: `1:30`, `1.30`
  (1h 30m), `1.05` (1h 5m), `1:30:20`, `1.30.20`. A dot without a unit must be followed by exactly
  two digits from 00 to 59, so `1.5`, `1.62`, `1.300` and `1.5.` are refused.
- With units, spaces and words are fine: `1h 30m`, `1h30m`, `1 h 30 min`, `1hr 30mins`, `2 hours`,
  `45 sec`, `2d 4h`. A number with a unit may be a decimal fraction of that unit: `1.5h` is 1h 30m,
  `1.30h` is 1h 18m, `1.62h` is 1h 37m 12s, `1.5m` is 1m 30s. A total that is not a whole number of
  seconds is refused.
The date range filter's From and To boxes read days the same way.

### Form fields

BaseField follows the Untitled UI input structure in Evlet's colours. Inputs, Link and Select
buttons, unit boxes and tag fields are 40 px tall with 14 px text and 14 px side padding, so a
form row lines up. At rest an input has a 1 px light grey border and a faint shadow; on focus
the border turns the accent blue, with no glow or ring, so nothing moves; with an error the border
stays rose on focus. The rich text frame, link pickers, selects, tags, date and time inputs and the
search boxes focus the same way; child table cells show the active cell's 2 px accent outline.
Buttons and other controls keep the page-wide `:focus-visible` outline, a solid 2 px accent line. The label is
14 px, weight 500, 6 px above the input, and the required `*` is the accent blue (its
`required_when` tooltip stays). `help_text` reads under the input in grey and is linked with
`aria-describedby`; an error replaces it while there is one. A help text that names fields (`"per {uom}"`,
`help_fields` in the schema) is filled in from the record as it changes (`helpTextOf(field, links)`), and a
child table cell shows it as a small subtext line under the value (`.g-sub`, inside the 35 px row)
([model-engine.md](model-engine.md#reactive-help-text)). A field with `tooltip` gets a ? icon
at the right end of the input (before a Select's or Link's chevron, between the input and a unit
box) that shows the text on hover and focus. Compact places keep their sizes: the record side
panel (`.fields`), child table cells, list filters and quick add. IBM Plex Sans is the font everywhere.

### Pickers

No field uses a browser control for picking (no native `<select>`, no `type="date"`). The
pickers open in a popover (`openPopover`), close on Esc or a click outside and give focus back
to the field. Every value they pick goes through the same parsing as typed text, and the server
checks it again.

- **Select** is a `Dropdown`: a button that shows the choice (or "Choose one"). Settings and
  Controls use the same `Dropdown`, so no page shows the browser's `<select>`. Click, Down or Up opens the
  list with the current choice ticked (`aria-selected`). Up and Down move, Home and End jump,
  Enter or Space picks, a letter jumps to the next choice that starts with it. From 8 choices
  the list has a search box. Clear shows when the field is optional and set. A retired choice is
  listed, disabled, only on the record that still holds it. Typing a letter on the closed
  button opens the list at it.
- **Date** keeps its DD-MM-YYYY input (or the person's date format) and adds a calendar button.
  Clicking the input or the button opens a month grid (weeks start on Monday, today is marked);
  Down or Alt+Down opens it and moves focus to the chosen day. Arrows move by day and week, Page
  Up and Page Down by month (with Shift by year), Home and End to the week's ends, Enter picks.
  The title opens a month grid, and its title a 12-year grid. Today and Clear (optional fields)
  sit below. Picking a day writes it and closes; in an InlineValue it saves at once, like Enter.
- **Date-time** adds hour and minute steppers (`role="spinbutton"`; arrows move by 1, the
  buttons move minutes by 5) and Now, Clear and Done. Times are the person's zone (GST by
  default); the value is stored in UTC.
- **Time** has the steppers, common times (09:00, 12:00, 13:00, 17:00), Now, Clear and Done.
- **Duration** has hour and minute steppers and common lengths (15m to 8h).
- **Date range** (`DateRangePanel`) offers presets (Today, Yesterday, This week, Last 7 days,
  This month, Last month, Last 30 days, This quarter, This year, Last year) or a first and last
  day on the calendar, in either order, with the days between shaded. Apply reports
  `[first, last]`.
- **Grouped search** (`GroupedChoiceList`, and `GroupedPicker`, the button that opens it) searches a
  long list of choices in groups, such as a model's fields and then each child table's: every
  word typed must appear in the group, label or value. It draws at most `limit` (100) matches,
  says how many more there are, and picks with arrows and Enter. The list filter builder uses it
  for the field of each row ([ui.md](ui.md#filters)).

### Side boxes

A Currency field shows its currency symbol in a box beside the input (before it unless the site puts the symbol after the amount), a Percent field `%` after it, and an
Integer or Decimal its `suffix` after it (and after the value at rest: `5.00%`, `8 hours`). The
currency code comes from the schema: `currency` when it is fixed (on the field, or an app
setting the server read), or `currency_source` when it lives on the record (`{"field"}`) or on a
linked record (`{"link", "field", "model"}`). `currencyFor(field)` follows the source as it
changes, so picking another customer changes the box from AED to USD. Linked records are read
through `LinkSource.record()`, batched with Link titles (one list request per model). Lists use
`currencyIn(meta, value)` with the row's values. An empty or unreadable source shows AED.

The site decides how each code looks ([controls.md](controls.md#currencies)). The app calls
`setCurrencyDisplays(schema.currency_display)` once the schema loads; `currencyDisplay(code)` gives
`{symbol, image, position, space, tint}`, with the code before the amount for codes the site did not
change. `formatMoney` writes the text symbol on its side (an image reads as its code, a right-to-left
symbol is isolated with FSI and PDI); `moneyChild(value, code, scale)` and `Money(value, code)` in
`ui/money.ts` give the same text, or a `<span class="money">` with an `<img class="money-img">` at
text height when the symbol is an image. `CurrencySymbol(code)` is the symbol alone: the side box
uses it, before the input for a prefix and after it for a suffix. Number formatting is unchanged.

The Link field's record mark is the 20 px `org-mark`; it never stretches.

#### Going to the linked record

A Link value opens the record it points at. Read only (a locked step, a read-only field, a viewer),
the value is an ordinary link (`a.link-to`) to the record page: the router opens it in the page, and
Cmd or Ctrl click and a middle click open a new tab. Editable, the field keeps its input and mark; on
hover the mark gives way to the `arrow-up-right` icon (`a.link-go`, the one Controls uses), nudged
2 px up and right over 150 ms, with an `Open <title>` hint. The arrow is its own focusable link with
that `aria-label`; a click anywhere else in the field still edits it. `prefers-reduced-motion` turns
the nudge off. The record page's fields, the side blocks' InlineValues and child table cells all use it;
lists and filter fields don't.

Where a record opens comes from `LinkSource.href(model, id)`: `apiLinks(api, schema, { recordHref })`
answers it with the app router's record URL, and with `null` when the target model is not in the
person's `/api/schema` (the server leaves out models the role cannot read) or is a child table's model.
No value, or `null`: no link and no arrow. It is display only. The record's route still checks the
account, tenant and row, so a record the person can't see shows the page's normal 404 or 403. Pass
`goto: false` to `FieldControl` to leave it out.

`LinkSource.search(meta, text, filters, context)` finds the options. `apiLinks` asks the search route
(`api.search(model, { q, link, values, limit })`, `GET /api/{model}/search`); on a form, `context` names
the Link (`<model>.<field>`) and holds the form values its filters and option read
(`linkContext(field)` in `model/links.ts`), so the server applies the filters and builds each option's
subtext. Each option is a `LinkOption` (`id`, `title`, `subtitle`): the dropdown shows the title with the
subtitle below it, smaller and muted. `apiLinks(api, schema, { quickCreate })` adds **Create new**:
`canCreate(meta)` is true when the target is in the schema with `permissions.create`, is not a child
table's model and is not read-only, and `create(meta, text, values)` runs the app's quick form
(`app/quick-create.ts`). A LinkSource without `create` offers no Create new.

### Stat cards

`StatCard` shows one number in a thin card, about 60 px high: a small muted label over the value
(18 px), and optionally a caption beside the label, an icon chip on the left, an accent and a trend
line on the right. Nothing adds a row, so every card in a strip has the same height.
`SummaryStrip(stats)` puts up to four of them in a row that wraps: four across when there is room,
never narrower than 180 px a card, two across on a phone. The list's measures and the record's
summary strip both use it.

```ts
import { Sparkline, StatCard, SummaryStrip } from './evlet/ui';

StatCard({
  label: 'Budget',                   // small and muted
  value: () => formatMoney(total.get()), // a string or a node, plain or as an accessor or cell
  note: 'Filtered by a rule',         // optional caption beside the label, after a dot
  empty: 'None',                      // optional muted text for an empty value
  icon: 'wallet',                     // optional, on a 24 px tinted chip at the left
  tone: 'teal',                       // 'neutral' (the default) or a tint
  trend: () => monthly.get(),         // optional numbers for a 64 x 24 sparkline at the right
  trendLabel: 'last 6 months',        // optional, for the sparkline's spoken summary
});
SummaryStrip([{ label: 'Total', value: 'AED 25,200.00' }, { label: 'Lines', value: '4' }]);
Sparkline({ values: [3, 5, 4, 9], tone: 'blue', label: 'Deals' }); // an SVG element, or null
```

- **Look.** The card uses the theme's surface, border and card radius (`--r-lg`), so it follows
  light and dark themes. Colour stays small: the tone tints the icon chip and the trend line, or
  draws a small dot before the label when there is no icon. On a phone, or when the card has a
  trend line, the chip hides and the dot shows instead, so the value keeps its room. The background never fills with colour. The caption is visible text, cut short
  with an ellipsis when the card is narrow (its full text stays in the page for screen readers and
  in a tooltip), never only a tooltip. The value shrinks a little in a
  narrow card before it is cut short.
- **Value.** A string, or a node shown as is, such as a currency symbol image followed by the
  amount; an image in the value scales with the text. The card is a named group whose name joins
  the label, the value's text (an image counts as its alt text) and the caption, so
  `<img alt="AED">508,000.00` reads as "Budget, AED 508,000.00". `spokenText(value)` builds that
  text.
- **Tones.** `neutral`, `blue`, `green`, `amber`, `rose`, `violet`, `teal` and `slate`, the
  names Select colours use. A tone sets `--stat-c` (the accent) and `--stat-bg` (the chip) on the
  card; a stylesheet can set those two on `.stat-card` for its own accent. An unknown tone becomes
  slate, so a class name is always safe.
- **Trend.** `trend` takes numbers in order, oldest first. `Sparkline` draws a thin line with a
  light area under it and a dot on the last point, with no axes. Values that are not finite numbers
  are skipped, and with fewer than two left nothing is drawn. The line is an image with a spoken
  summary, such as "Budget trend, last 6 months: 6 points, from 3 to 9, low 2, high 10"
  (`trendSummary(values)` builds it). A reactive `trend` redraws when it changes.
- **Measures on a list.** Each declared measure is a card with an icon for its function (`hash`
  for a count, `wallet` for a sum of money, `chart-column` for another sum, `arrow-down` and
  `arrow-up` for a lowest and a highest value). A measure's `color=` is its accent; the others take
  blue, teal, violet and amber in turn. A measure with a `where` has the caption "Filtered by a
  rule". A measure with `trend=` gets a trend line: the list asks
  `GET /api/{model}/aggregate?measures=<name>&group_by=<field>:<grain>` with the list's filters and
  search, a moment after they settle (with the strip's refresh), and `trendValues()` in `app/meta.ts`
  takes the last `points` periods up to the latest one with records, in date order, counting a period
  without records as 0 for a count or sum (a gap for a lowest, highest or average). A failed request
  hides the line.
- **The record's summary strip** uses neutral cards with no icon, so the record header stays the
  coloured part of the page.

A screen composed by hand from a record store:

```ts
import './evlet/ui/styles.css';
import { mount } from './evlet/dom';
import { ChildTable, DocFrame, DocHeader, FormSection, LockBanner, SideBlock,
  KeyValueList, SummaryStrip, TabPanel, Tabs } from './evlet/ui';
import { cell } from './evlet/reactive';
import { formatMoney } from './evlet/model/format';
import { RecordStore } from './evlet/model/record';

const record = new RecordStore({ api, schema, model: 'order' });
await record.open(42);
const tab = cell('details');
const tabs = Tabs({ tabs: [{ id: 'details', label: 'Details' }, { id: 'lines', label: 'Lines', count: () => record.table('lines').rows.get().length }],
  active: tab, label: 'Order', doc: true });

mount(document.querySelector('#app')!, () => DocFrame({
  tint: 'blue',
  main: [
    // The title row: the type's icon tile, the title and its status, actions on the right, key facts under it.
    // subtitle: one muted line under the title; image: a picture left of the title in place of the tile; tools:
    // small buttons at the end of the title row.
    DocHeader({ type: 'Order', icon: 'receipt', tint: 'blue', title: record.field('title'), subtitle: () => 'Desert Rose Retail' }),
    LockBanner({ lifecycle: () => record.field('stage').value.get() === 'won' ? 'locked' : 'draft', state: 'Won' }),
    SummaryStrip([{ label: 'Total', value: () => formatMoney(record.field('total').value.get() as string) }]),
    tabs,
    TabPanel(tabs, 'details', tab, () => FormSection({ title: 'Details', fields: ['title', 'customer', 'stage', 'due', 'total'].map(name => record.field(name)) })),
    TabPanel(tabs, 'lines', tab, () => ChildTable({ table: record.table('lines'), columns: ['product', 'qty', 'rate', 'amount'] })),
  ],
  side: SideBlock({ title: 'Key fields', body: KeyValueList([record.field('stage'), record.field('total')]) }),
}));
```

- **Tabs** and **TabPanel** are for screens of your own (a list's tabs use Tabs); the record page has no
  tabs since 0.4, and `sticky` and `keepTabPlace` went with them. `Tabs({ pills: true, ... })` draws pills,
  as a list's tabs are: a tab's `tint` puts a dot in that colour before its label, the count is a chip, and
  the tabs that don't fit the row go in a **More N** menu at its end (measured with ResizeObserver; without it
  the first tab and `PILL_TABS_SHOWN` (5) more stay in the row). The chosen tab always stays in the row. With
  `pills` the returned element is the row (`.pill-row`) around the tablist, and TabPanel takes it as before.
- **InlineValue** reads first and edits in place: click or Enter opens the field's input,
  and for a Link, Select, date, date-time or time field its picker too, in one step (a `Control`'s
  `open()`; Tab onto the value opens nothing, and Esc in the picker closes it and keeps editing).
  Table cells do the same on a click, Enter or F2, but not when typing starts the edit.
  Enter saves (one field, through `record.save()`, no Save button), Esc cancels, leaving the
  field saves. Focus returns to the value after Enter or Esc; after Tab or a click elsewhere
  it stays where the user went. Text the user did not change is never written, so a
  date-time keeps its seconds. A refused save keeps the input open with the server's message;
  a conflict says "Someone else changed this record. Reload to see their changes." and offers
  Reload, which reads the record again and keeps the typed value to save again. A saved value
  confirms with a toast that has Undo. A Boolean is just its switch, at rest and while editing:
  no Yes or No text, no edit button and no input box. Click, Space or Enter flips it and saves at
  once (with Undo); the focus ring goes round the switch. A value that can't change shows the
  switch disabled, with the reason on hover. A Boolean in a form or a table cell editor is the
  same bare switch; a table cell at rest still reads Yes or No.
- **ChildTable** binds to a record `Table`: click or Enter edits a cell, Tab and Shift Tab move
  across editable cells and wrap rows (from a cell being edited or not; past the last cell Tab
  goes on to the Add row placeholder), Enter moves down (in a new last row, after typing, Enter adds the next row), Esc cancels, arrow keys move between cells. One cell is
  active at a time and it holds the focus (a roving `tabindex` in a `role="grid"`): a click or tap
  focuses the clicked cell, a cell that can't be committed keeps the focus, and an unchanged cell
  never blocks moving on. A choice from a dropdown, Link search or picker commits the cell and
  returns the focus to it, so Tab goes to the next cell and Enter to the cell below. Typing starts
  editing (on a Link cell it opens the search with what was typed), Alt and an
  arrow moves a row. The table's last row is a quiet **Add row placeholder** (a muted plus, "Add row", and "or add a
  section" when the schema has sections), above the total line: a click or Enter on it adds a row there and puts the
  cursor in its first editable cell. It is hidden while the lines are locked or read only and at `max_rows`. An empty
  table that can take rows shows only its header and this placeholder, with no total line and no totals under it; the
  total line comes back with the first row. An empty table that can't take rows says "No rows yet" (on a record page,
  "No … yet"). The header row has a light `--bg-muted` tint; header rows are 34px and body, placeholder and total rows
  35px. With rows
  selected (a section row's checkbox selects the section alone), the title bar shows "N selected", **Duplicate** (copies
  without ids, directly after the last selected row; a selected section with its lines) and **Delete** (a deleted
  section keeps its lines), none of it on a locked table. Rows can be added, duplicated
  (with their rows of rows, as new rows), removed with Undo (`Table.restore()` brings back
  the same rows with their ids and rows of rows; Undo is refused with a message while the
  record saves or the lines are locked), moved by their drag handle (mouse, touch, or Space and
  the arrow keys), and the table can take over the view (focus view). Columns fit the table's width
  before it scrolls sideways (`fitColumns`): each column shrinks toward a minimum for its type, then
  low-priority columns hide (long text and lists first, then calculated values, then from the right;
  never the first, a pinned, a required or a summed column), and "2 more columns" in the toolbar opens
  the row editor, which shows every field. Only when the kept columns at their minimum still don't
  fit does the table scroll sideways. A column the person resized keeps its width. A row's **Edit** (the pencil
  by its number) opens the **row editor** in focus view. The table's bar becomes a plain title line ("Items 4",
  then the focus and Columns buttons as small square icons, no record strip). On the left, about a quarter of the
  width, the table stays, cut down to its control column and first column: its section rows, each row by its title
  (a Link as the linked record's title, never its id; an empty one shows the field's placeholder, muted) and the
  total line. The open row is marked and its pencil ringed. The first column is not edited inline while the
  editor is open: a click or Enter on a row's title opens that row, and on the open row closes the editor. On the
  right, a card with the row's number, title and a one-line summary ("4 × 2,228.26 = 8,913.04": two values typed
  in and a calculated one, else the first values set), previous, "1 of 3" and next (also Alt and an arrow) and
  Close; then the row's form (empty inputs say "Not set"), nested tables after it, and Delete line, Insert below
  and Done. Esc closes the editor, then focus view. A narrow window shows the card alone. A click on a section's
  title shows or hides its lines, with the editor open or not; a double click (or F2) renames it. `rowForm(row, field)` draws the
  form instead of the default grid of fields, and `controls(api)` hands the caller the table's
  `focused`, `toggleFocus()`, `columns(anchor)`, `sectioned`, `addSection()`, `add()`, `selected`, `editable`,
  `duplicateSelected()` and `deleteSelected()` for buttons of its own (the compact record page puts the selection
  on the table's title line: "Items 4", "2 selected", Duplicate, Delete).
  A Table whose schema has `"sections": true` takes **section rows** (`{"id", "section": "<label>"}`
  among its rows in a payload, `Table.sections` in the store): each is a full-width heading with a
  drag handle, a chevron that hides its lines, its label (renamed in place), "N lines", and the sums of
  its own lines in the fields the schema's `section_sums` names (none without it). Each open section but the last
  ends with its own Add row placeholder, which adds at the end of that section's lines; the table's last one adds
  at the end of the last section and offers "or add a section" (a new section starts with its label in edit). A
  closed section shows none, and adding into it opens it. New rows keep their place through the change set's
  `order`, so a save and reload shows them where they were added. Deleting a section keeps its lines; a locked or confirmed record offers no section edits.
  A section dropped on another section lands above it (`Table.moveSection(key, before, ahead)`).
  Line pages count lines only, each page bringing the section rows before its first line. Once a table
  has a section row it draws every loaded line instead of only the rows in view: section rows differ in
  height and a closed section hides its lines, which the fixed-height window can't place. Lines still load
  a page (100) at a time, so the DOM grows only as far as the person scrolls in more. A table without
  section rows stays virtualized. A save sends
  sections as `{_key, section}` to create (`_row_ids` maps the key back), `{id, section}` to rename, their
  ids to delete, and `order` with rows and sections whenever a section changed; Duplicate copies them as
  `{section}` entries in their places. Without the key the table is as before. With `heading` (the record's type,
  icon, mark, title, number and a `footer` such as the form's save bar), focus view keeps a compact
  record header above the table and the save bar below it, outside the rows that scroll; on a phone
  the header is one line. Esc or Back to form returns to the form. Under 480 px the control column
  and the first column get narrower; the control column drops the row number but keeps a narrow drag
  handle, so rows and sections still reorder by touch. The footer and the totals under it come from the parent's calculated
  sums over the table (`total = lines.sum("amount")`). A column's sum shows once: in the total line while
  the column shows, and under the table only while it is hidden; totals built from those sums (a grand
  total) stay under the table. A table whose schema entry has `totals` (`Table(totals=...)`) shows those fields
  of the parent instead, as a stack (`.g-totals`, one `.g-tl[data-field]` line each, the last `.gt`): each is a
  read-only value or, while `field.editable` holds, its `FieldControl` with its error, and is hidden while its
  applies rule is false. Only rows in view are in the DOM.
- **DataTable** sorts (exact for decimals), resizes (double click resets), reorders columns
  (drag a header, or Alt and an arrow, within the pinned or the scrolling range), pins columns on
  the left (`pinned`, default 1, or the saved range), selects rows, moves with the arrow keys and
  opens with Enter. Widths, order, hidden columns and the pinned count (`pinned`) live in a
  `TablePrefs` cell the screen saves per user; prefs saved without `pinned` keep the table's
  default.
- **ColumnsMenu** is the Columns menu of ChildTable and the report page: show or hide each column
  (one stays shown), drag a grip to reorder (mouse, touch, or the keyboard: Space lifts, the arrow
  keys move, Space or Enter drops, Esc cancels, announced as "Phone, position 3 of 5"), and a
  Pinned range at the top whose divider can be dragged too. The pin button pins a column at the end
  of the range or unpins it to the start of the rest. One column always stays unpinned, and the
  menu warns, without blocking, when pinned columns take more than 60% of the table's width.
  Every pinned column is sticky, with its own left offset, in the header, cells and totals. The
  dragging is `dragList` (`ui/draglist.ts`), with the divider as one more item in the list. When the frame is wider than the columns, the last column
  takes the spare width, so the header and row rules reach the edge; the child table does the same.
  `current` marks the row open beside the table (`aria-current`) and keeps it in view; `onMove`
  reports the row the arrow keys move to, so a side panel can follow.
- **SplitView** puts a side panel beside a main area. The divider is a `separator`: drag it, move
  it with Left and Right (Home and End for the widest and narrowest), double click to reset. The
  width is a cell the caller keeps; the panel takes at least `minSide` (380 px) and at most 70
  percent, leaving `minMain` (320 px). Below `breakpoint` (900 px) the panel covers the main area
  and `overlay` says so.
- **FormSection** with `fold` is a **FoldSection**: a heading button with `aria-expanded`, `aria-controls` and a chevron, a summary and an error
  count while closed, and `hidden` on the closed body so Tab skips it. A `Folds` holds one form's state: the
  person's choices (a preferences cell of title to open) over each section's start (open on a new record when it holds a
  required field that applies, then `collapsed`, the phone rule, `'empty'`). A number still at a zero default (0, 0.00 that nobody typed) counts as empty for the summary and
  for `'empty'` (`isBlank(field)`); `reveal(title)` opens one for now and `reset()` forgets the choices. `revealField(root, name)`
  opens the section holding a field and focuses it. `flowGrid(cells, flow)` lays a section's fields out
  across then down, or down each column with full-width fields as breaks, in DOM order.
- **dragList** reorders items in one or more lists. Mark items `data-drag-item="<kind>"` with
  `data-drag-id`, the lists they may sit in `data-drop-zone="<kind>"` with `data-zone`, and give each item a
  handle button `data-drag-handle="<kind>"`. Pointer (mouse, pen, touch): press a handle and move past
  4 px; the item under the pointer shows where it lands. Keyboard: Space or Enter lifts, arrows move
  (across list edges), Space or Enter drops, Escape puts it back. Every step is announced in a polite
  live region. Listeners sit on `root`, so the lists may be redrawn after each `move`.
- **enterMovesToNextField(root, on)** makes Enter and Shift+Enter move between the `[data-field]` blocks
  under `root` while `on()` is true.
- **initialFocusField(model, layout)** names the field a new form focuses first: `model.focus`
  (`Meta.focus` on a model or a prompt) when that field is in an open section of `layout` and can be
  edited, else the first field of an open section that shows and can be edited (not read only,
  calculated, hidden or locked). **autofocusForm(root, choose,
  before)** focuses that field's control once `root` is on the page, except on a touch device
  (`keyboardFirst()` in `core.ts`) or when the focus moved away from `before` while the form loaded.
  **layoutFocusOrder(sections, shown)** puts a form's sections in the order the record page shows them
  (`shown` is their labels, the primary area first).
  The record page uses all three for new records and prompts use the first two on open ([focus on new forms](ui.md#focus-on-new-forms)).
- Popovers anchor to their button and close on Esc or an outside click. `openPopover(anchor, render,
  { align: 'side' })` places the panel beside the anchor on its right, top edges level (the Workspace
  card), and below it when there is no room; `'left'` lines up the left edges and `'auto'` (the
  default) picks the side that fits. Dialogs focus their
  first field (the dialog itself on a touch device), keep Tab inside, save on Cmd Enter and return focus on close; toasts sit in a
  polite live region that the app creates at mount with `mountToasts()`. A popover stays open
  when a phone keyboard resizes the window while the user types in it. `apiLinks()` reads
  link titles in batches (one list request per target model with `id__in` for the titles a page
  asks for in one turn, none for a record already read or being read), keeps them for the session
  and forgets them when it ends; `recordOf(field)` gives a field's record store. Data is always text: nothing a record holds is parsed as markup.

The Library page (`ui/library.ts`) lists all 118 components of the design catalog with their
details and a live demo for each one built here; the rest are marked for the screens phase.
The development entry (`frontend/evlet.html`, `src/evlet/dev.ts`) runs it against a sample
order replayed from `api-fixture.json`, so record-bound components work without a server. It
is not part of the production build.

### Deviations from the mockup

For the owner to review. Small text must meet WCAG AA (4.5:1, design README section 9), so
these token values differ from `docs/ui-design/reference/styles.css`. Hues are kept; only
lightness moved.

| Token | Theme | Mockup | Now | Contrast now |
|---|---|---|---|---|
| `--fg-3` (secondary text) | light | `#858b99` | `#676d7c` | 5.2:1 on white, 4.6:1 on `--accent-soft` |
| `--fg-4` (icons, faint marks) | light | `#a9aeb9` | `#868d9c` | 3.3:1 on white (non-text, 3:1) |
| `--t-blue` | light | `#3466e6` | `#3365e6` | 4.5:1 on its pill |
| `--t-green` | light | `#159452` | `#128047` | 4.5:1 on its pill |
| `--t-amber` | light | `#c27a0a` | `#9e6308` | 4.5:1 on its pill |
| `--t-rose` | light | `#d6435b` | `#cf2d47` | 4.5:1 on its pill |
| `--t-teal` | light | `#0e8f8a` | `#0c7c78` | 4.5:1 on its pill |
| `--fg-3` | dark | `#7d8494` | `#868d9d` | 5.0:1 on `--bg-muted`, 4.6:1 on `--accent-soft` |
| `--accent` (links, marks) | dark | `#5b80f5` | `#6488f6` | 4.7:1 on `--accent-soft` |
| `--accent-hover` | dark | `#6d8ef7` | `#7593f7` | follows `--accent` |
| `--fg-4` | dark | `#5c6270` | `#626978` | 3.0:1 (non-text) |

Text that used `--fg-4` (field hints, grid placeholders, hidden-column labels, the palette
placeholder, empty quick-access labels) uses `--fg-3` instead.

White text on the mockup's dark `--accent` is 3.6:1, so filled accent surfaces (primary
buttons, ticked checkboxes, the current step, chosen calendar days, badges) use
`--accent-solid` instead; text on a solid `--t-*` fill (Success, Delete, a document's current
step) uses `--on-tint`, which is dark in the dark theme.

### Themes

Light, dark and system ("match my device") are a person's Settings choice, kept on the server
([settings.md](settings.md)). All colours are custom properties on `:root` in `ui/styles.css`:
light values on `:root`, dark values under `@media (prefers-color-scheme: dark)` guarded by
`:root:not([data-theme="light"])`, and the same dark values again under
`:root[data-theme="dark"]`, so an explicit choice wins in both directions and "system" needs
no script. Each block also sets `color-scheme`, so scrollbars and native controls match.

| Token group | Use |
|---|---|
| `--bg`, `--bg-subtle`, `--bg-muted`, `--side-bg`, `--surface`, `--overlay` | Grounds, cards, popovers and the dialog scrim |
| `--border`, `--border-strong`, `--divider` | Lines |
| `--fg`, `--fg-2`, `--fg-3`, `--fg-4` | Text from strongest to faint; `--fg-4` is for icons and marks only |
| `--accent`, `--accent-hover`, `--accent-soft`, `--accent-ring` | Links, active marks, selected rows and focus borders (`--accent`); `--accent-ring` is a light tint for selected tiles, never focus |
| `--accent-solid`, `--accent-solid-hover`, `--accent-fg` | A filled accent surface and the text on it |
| `--t-{blue,green,amber,rose,violet,teal,slate}` and `-bg` | Tints: icons, pills, charts, validation (`--t-rose`) |
| `--on-tint` | Text on a solid `--t-*` fill |
| `--inverse-bg`, `--inverse-fg`, `--inverse-ok`, `--inverse-hover` | Toasts, tooltips, the bulk bar and the Settings save bar (dark in light, light in dark) |
| `--knob`, `--shadow-*` | The switch knob, shadows, sticky column edges |
| `--swatch-*` | The theme pictures in Settings (the same in both themes) |

Components and screens use tokens only; `color-mix()` over a token is fine for a translucent
shade. `tests/theme.test.ts` fails on any colour literal (hex, `rgb()`, `hsl()`, named white or
black) in a stylesheet outside the token blocks or in an inline style, checks that both dark
blocks are the same and that every colour token has a dark value, and checks WCAG AA contrast of
the token pairs in both themes: 4.5:1 for text (each text token on each ground, the accent on its
soft ground, text on solid fills, each tint on its pill) and 3:1 for icons, the focus outline and
error lines. Add a pair there when a new token carries text.

`ui/theme.ts` is the runtime API:

```ts
import { applyTheme, resolveTheme, systemScheme, currentTheme } from './evlet/ui';

applyTheme('dark');              // data-theme="dark" on <html>, browser bar colour, evlet_theme cookie
applyTheme('system');            // removes data-theme: the stylesheet follows the device
systemScheme().get();            // 'light' | 'dark', a cell updated when the OS setting changes
resolveTheme('system');          // what shows now: 'light' or 'dark'
currentTheme();                  // the theme the page was served with
```

No flash on load: the server writes `data-theme` on `<html>` (and `"theme"` in the config
block) for the signed-in person before any script runs, and the stylesheet is in `<head>`. The
sign-in page reads the `evlet_theme` cookie that `applyTheme` leaves, so it opens in the
browser's last theme. `index.html` also carries `<meta name="color-scheme" content="light dark">`
and a `theme-color` for each scheme. The Vite development server has no config block, so there
the page follows the device until the person's settings load.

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
| `nav-icons.ts` | The navigation icons ([ui.md](ui.md#navigation-icons)): one icon per shortcut kind, per shell element and per Explorer view |
| `workspaces.ts` | `workspaceNav(schema, links, fallback)`: the sidebar's workspaces, sections and shortcuts from the schema's `workspaces` (the per-app fallback for an older server), `listQuery`, `activeShortcut(nav, path, prefer)`, `replaceWorkspaces` after a save, `customizeAccess` for the switcher's Customize button, and the app each model and report belongs to |
| `workspace-editor.ts` | The workspace editor ([ui.md](ui.md#customizing-workspaces)) over the Controls workspace routes |
| `explorer.ts` | The Explorer ([ui.md](ui.md#explorer)): Reports, Ledger reports (when there are any), Data and Dashboards at `/?explorer=<view>`, and `openExplorer` on the last view used |
| `recents.ts` | The history button on the right of the top bar, left of notifications: this session's recent records, newest first, with the model and when each was opened |
| `docs.ts` | The Docs landing page after sign-in |
| `list-page.ts` | List page and board per model |
| `record-page.ts` | Record (doc) view and new records; moves and actions open their forms through `prompts.ts` |
| `prompts.ts` | Prompts ([prompts.md](prompts.md)): the prompt modal on the record engine, `openService()` and `follow()` for outcomes |
| `report-page.ts` | Reports ([reports.md](reports.md)): the index, one report's filters, rows, totals, chart, Export and Print |
| `palette.ts` | Command palette (Cmd or Ctrl K), with the Explorer button at the end of its field |
| `client.ts` | The API client plus the routes the screens use, and the last detail per record |
| `meta.ts` | What the screens read from the schema, with the optional keys of later phases, and the reports a role may run |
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
([reports.md](reports.md)); `/controls` loads Controls as its own chunk (`frontend/src/evlet/controls/`,
see [controls.md](controls.md)); any other address opens Docs. The earlier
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
  (`form.<model>.open`, by title; [collapsible sections](ui.md#collapsible-sections)); child tables are the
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
  full page ignores `panel` ([ui.md](ui.md#what-a-side-panel-shows)).

### What the model decides

| Model | Screen |
|---|---|
| Fields the role can read | The only fields shown anywhere; the rest are absent, not hidden |
| `permissions.create`, `update`, `delete` | New buttons and menu entries, editing in place, bulk Delete and the record's Delete. Every screen asks `can(model, verb)` (`model/schema.ts`): never on `Meta.api = "read"`, and an absent permission means no. Display only; the server checks every write |
| `Meta.list_fields` | List columns (up to eight, without `id`); without it the first eight visible fields that are not `column=False` |
| `column=False` on a field | Out of the list's default columns and the Table grid's default columns (it starts hidden in the Columns menu, and Reset columns hides it again); still on the form and the row editor, and still read for each row, for example as a currency source |
| `Meta.title_field` | The record title (edited in place) and the pinned first list column |
| `Meta.search_fields` | The list search box; Link dropdowns, record pickers and the palette search the title and these fields fuzzily, ranked ([model-engine.md](model-engine.md#record-search-and-link-options)) |
| `Meta.option`, `Link(option=)` | Each Link option's title and the muted subtext line below it, built on the server |
| `Meta.layout` | The record page in two zones, from `record_layout` in the schema: every block marked `main` (`Main` groups of fields, a titled one under a small heading, and `Main` Tables) drawn open first, in order, never collapsing; then every other block (sections, `TableSection`s, Related lists, Html and charts) as "more information" rows that start closed. Without a main block the first section is the main zone. Readable fields the layout leaves out follow under Other, and Tables it leaves out after it; the row editor follows the same rules over the row model's layout ([ui.md](ui.md#record-layouts)) |
| `Meta.open_in` | `"page"` (default) opens a record from the list on its own page; `"panel"` opens it in a side panel beside the narrowed list. The Controls list view and the person's layout menu can change it (see [Side panel](#side-panel)) |
| `Meta.list_tabs`, `Meta.list_tab` | The list's tabs: All and one per value of a State, Select or Link field (the State without `list_tabs`, none with `list_tabs = None`), with counts from `GET /api/{model}/list_tabs`, and the tab the list opens on (`"all"` by default). A Link shows its 8 most used values, labelled by title ([ui.md](ui.md#list-tabs)) |
| `Meta.board` | Names the model's State field, such as `"stage"`, to offer a List and Board switch on its list; the board has one column per state. Without it the list has no board, and `?view=board` opens the table. Any other field fails registration |
| `Meta.autosave` | `True` (default): leaving a record with unsaved edits keeps them for later instead of asking to discard them; `False` keeps the leave prompt ([ui.md](ui.md#unsaved-changes)) |
| `Table(...)` | Its own block, never a field: in the main zone (`Main('lines')`, or every Table of a model without `Meta.layout`) or as a row of more information (`TableSection`), always with its title bar, total line and totals (ChildTable, paging in over 100 rows) |
| `compute=`, `initial=`, `applies_when`, `required_when`, `locked_when` | Calculated hints with the rule, initial-value hints, hidden, required and locked fields with the reason |
| `@action` (arguments or `inputs`) | Header buttons; an action with inputs opens the prompt the server answers for them, and a move's remark and asked fields open in the same modal (`openForm`). An action that returns a Prompt opens it; an `Outcome` is followed (a toast, a record, a new record to review) |
| `Prompt` ([prompts.md](prompts.md)) | A modal built from the record engine when an action or an `@api` shortcut returns it; it calculates in the browser and submits through its ticket. `Outcome(new=...)` opens New filled in, with a note |
| `State` with rules | List tabs per state unless `Meta.list_tabs` names another field (counts from `GET /api/{model}/list_tabs`), a board when `Meta.board` names the State, a header status badge (`show="badge"`, the default) or the stage bar (`show="bar"`) or neither (`show="none"`), move buttons; the badge and the bar offer only the moves this person may take now (`allowed` in `_moves`), the rest are plain text; blocked moves stay visible and say why (`_moves`). With a state tab chosen, the board shows that one column; tabs by another field narrow the cards and keep every column. A board move offers Undo only when a declared move leads back for this role; a move that asks for values is made from the record, whose dialog asks for them |
| Locked steps, `versioned=False` | Lock banner; only the declared fields stay editable; lines lock |
| A rule with `remark` | The move dialog asks for the remark, required when `_moves` says so |
| `Sequence` (Phase 7) | The number in mono as the title; "Number assigned on ..." until then |
| `Meta.measures` (Phase 9) | Model-level measures as stat cards over the list (following its filters and search), board column counts and totals of the first declared sum measure (from the aggregate route, with the measure's `where`, as exact amounts); per-record measures in the record's summary strip |
| `Meta.status`, `Select(colors=...)` | A status badge in the record header and the same badge in the list column; never a button unless it is the State with moves to offer |
| `Meta.key_fields` (Phase 10) | The header's subtitle (the first two with a value); the fields themselves show in the form. Never the summary strip |
| `Meta.cards`, `Main`, `Section(description=...)`, `TableSection` | The compact record page: key cards, the main zone, collapsible "more information" rows ([ui.md](ui.md#compact-record-page)) |
| Calculated fields, per-record measures | The summary strip, at most four: calculated values the header facts don't show, then per-record measures. No strip when nothing is left; `Meta.summary = False` turns it off |
| `Meta.relations` (Phase 10) | The Related section after "more information": closed, a chip per relation with a count badge (one read counts them all); open, every relation, an empty one as one line with no table or 0. Rows load when shown, five at a time with a pager, and View all opens the filtered list ([ui.md](ui.md)) |
| `Meta.side_blocks` | `files` keeps the attachments in the side column (without it they go); `related` keeps the automatic Related section when the layout lists related records itself. `key_fields` and `info` are accepted and change nothing |
| `panel=False` on a field, `Section` or `Table`; `Meta.panel_summary = False`; `Meta.panel` | What a record opened in a list's side panel leaves out, or (`Meta.panel`) the only parts it keeps, in order. The schema carries `panel` only when something is hidden; the full page ignores it ([Side panel](#side-panel)) |
| `copy=False` on a field or `Table`; `Meta.duplicate = False` | What a record's Duplicate leaves out of the new record, or (`Meta.duplicate`) no Duplicate action at all. Duplicate shows only with `permissions.create`; the schema carries `copy` and `duplicate` only when off ([ui.md](ui.md#duplicate)) |
| `attachments` | The Attachments block of the side column, with upload and a remove button on each file (asks first) for roles that can update while the record is not locked |
| Activity (Phase 8) | Activity in the side column: entries by day with actors named from the page's `users` (the engine as "The system") and a RelativeTime each, field changes old and new, Table rows counted, moves, numbers, files, messages, calls and follow ups with their due date, assignee and done state; entries marked `partial` say some details are hidden. The note box shows only when the schema's `activity.kinds` lets the role post a note |
| Every record (`_audit`) | Created and Modified in the record footer, as relative times with who ([Relative times](#relative-times)), with the record ID and Copy link. More has Copy record ID and Copy link |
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
([ui.md](ui.md#sidebar-and-workspaces)).

Appearance, region, start page and sidebar counts are the person's Settings, kept on the server
([settings.md](settings.md)), and so is the theme ([Themes](#themes)). Layout preferences (sidebar, list column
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
diff; `tests/test_ui_contracts.py` records both again and compares). The finite engine and the
record store replay the shared finite-v1 scenarios (`finite-fixtures.json`).
`npm run bench:ui` measures the budgets; see "UI framework" in
[performance.md](performance.md).

## Limits of this phase

- Home, accounts, form dialogs, the layout control and Doc
  layout page are not built. Python pages and native panels were removed in 0.4.
- Bulk moves and deletes read each record first, one request per record.
- The board loads the first 100 records of the filter. Column counts and totals come from the
  server; the aggregate route has no search, so while searching columns count the loaded cards
  and show no totals.
- Reference fields are read only until the schema lists the models they may point to.
- State metadata (`record.state`) is read when the schema sends it.
- Lookups that a role cannot read stay pending; their saved results keep showing.
