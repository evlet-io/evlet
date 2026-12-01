# Record layouts

`Meta.layout` declares the record page as blocks in two zones. The **main zone** holds every `Main`
block, drawn open in the order declared; a main never collapses, at any width, on the page or in the
side panel. **More information** holds every other block, below the main zone, each a row that starts
closed. A block's kind decides its zone, not its place in the layout
([Compact record page](#compact-record-page)):

```python
from evlet import Chart, Count, Html, Main, Model, Ref, Related, TableSection

class Employee(Model):
    class Meta:
        layout = (
            Main(('full_name', 'email')),                       # untitled: no heading
            Main(('department', 'reports_to'), title='Team'),   # a small heading
            Main('skills'),                                     # a Table as a main block
            TableSection('skill_levels', collapsed='empty'),    # a Table as a row of more information
            Html('<p>Skills of <strong>{full_name}</strong> are kept with the record.</p>'),
            Chart('stat', y='people', model='employee', link='reports_to', label='Direct reports'),
            Related('employee', 'reports_to', label='Same department', filters={'department': Ref('department')}),
        )
        measures = {'people': Count()}
```

| Block | Zone | What it shows |
|---|---|---|
| `Main(fields, title=None)` | main | A group of fields. With a title it shows a small heading. |
| `Main('table_name')` | main | One Table, with its title bar (title, row count, Add, Focus, Columns), total line and totals: the inferred ones, or the fields its `totals=` declares. |
| `Section(title, fields, *, collapsible=True, collapsed=True, flow='rows', panel=True, description=None)` | more information | Fields. `collapsed` is `True` (closed, the default), `False` (open) or `'empty'` (closed while every field is empty). `('Title', fields)` is a section that can't collapse, so it starts open. |
| `TableSection('table_name', *, collapsible=True, collapsed=True, panel=True)` | more information | One Table, with the same title bar. `'empty'` is closed while the table has no rows. A Table name on its own is `TableSection(name)`. |
| `Related(model, link=None, *, label, filters, fields, limit, order)` | more information | Records of `model` whose Link `link` points to this record, `limit` a page (default 5, at most 20), with a pager and **View all**. `fields` are its columns, as many as it names up to 12. |
| `Html(content)` | more information | Text from the app. `{field}` shows that field of the record. |
| `Chart(type, x=None, y=..., *, model, link=None, filters, label)` | more information | Declared measures of `model` over the records that point to this one: `'stat'` numbers, or `'bar'` or `'line'` grouped by `x` (`'status'`, `'due:month'`). |

- **A Table is never a field.** It is always its own block, `Main('lines')` or `TableSection('lines')`.
  The form of 0.4.9, `Main(fields, 'lines', ...)`, still works: it reads as `Main(fields)` followed by
  `Main('lines')` for each Table named.
- **Nothing is lost.** Every visible field shows somewhere; `hidden=True` keeps it out, `applies_when`
  still hides one that does not apply, and `visible_when` hides one while it is false (keeping its value). A
  Table's `applies_when` and `visible_when` hide its whole block, in the primary area or as a row of more
  information ([Table rules](field-rules.md#table-rules)). Fields no block names go, in declaration order, to one last
  Section labelled Other (closed, like any section). Tables no block names follow it, each as a
  `TableSection` under its own label. On a new record a row of more information that holds a required
  field starts open. A layout need not name the title, name or State, which the header shows; left
  out, they still go to Other, where a new record fills them in.
- **Totals under a table.** Without `totals=`, the totals under a table are inferred: the parent's sums over its
  columns (a sum shows there only while its column is hidden) and the parent fields calculated only from those sums.
  `Table(Line, totals=("net_total", "discount_percent", "grand_total"))` replaces them with the named fields of the
  record, as a right-aligned stack in that order: label on the left, value on the right, the last line emphasized
  as the grand total. A calculated, read-only or locked field is a read-only value, formatted as in the form; a
  field the person may edit is edited in its line with its usual control, shows its error there, and recalculates
  the lines below it as it is typed. Tab reaches the stack after the table. A field whose `applies_when` or `visible_when` is
  false has no line, and a table with no rows, or hidden by its own `applies_when` or `visible_when`, shows no totals. A declared field keeps its line even while its column's
  sum shows in the total line, which stays as it is. The stack is the same in `Main('lines')`, a `TableSection`,
  a Prompt's table and the side panel, and takes the full width on a phone. A field in a table's totals counts as
  placed: it is not in Details or Other, and a block that names it again is ignored with a layout warning
  (a Prompt refuses the layout), so the field shows once. A role that cannot read the table still sees the
  fields it may read: in the block that names them, else under Other.
- **Names.** Every area keeps a stable name, its `name` in the schema, for `Meta.panel` and Controls: a
  section, and a `Main` with a title, by its title; the first untitled `Main` by the model's label and
  each later untitled one by the label and its number ("Employee 2"); a Table by its field name; a
  Related or Chart block by its label, Html as Notes, numbered from 2 when a name is already taken.
  The person's open and closed choices are kept by each row's title (that name, or a Table's label).
- **Without `Main`** the first group of fields is the main zone. A model without `Meta.layout` puts
  every field in one Details group and every Table after it, all in the main zone.
- **Tolerant layouts.** A wrong item never stops the app, the registry or the page: it is left out and
  the rest of the layout is used, and what it would have placed falls to Other or the trailing
  tables. That covers an unknown field or Table name, a name used twice (the first use wins), a
  Table named among fields, a field named where a Table is expected, an unknown option or option
  value (it keeps its default), an empty block, blocks past the limit of twelve, and a Related,
  Html or Chart block the registry cannot place (an unknown model, Link, filter, measure or
  placeholder). Each is logged once as a warning when the registry is built
  (`evlet.layout`, naming the model and the item), kept in `registry.layout_warnings`, and listed
  with the configuration problems on the Controls overview ("Part of the Employee layout is
  ignored"). `Html` and `Chart` arguments are still checked when the block is made.
- **No tabs.** A record page has no tabs. `Tab`, `Meta.tabs` and `Meta.default_tab` fail when the
  model is defined, with a message pointing to `Main` and `Section`. Activity is in the side column;
  Related is a section after more information.
- **`link`** is the other model's Link field to this one. Leave it out when there is exactly one.
- **Filters** use the list filter syntax on the other model's own fields, as a dict
  (`{'status__ne': 'done'}`) or a list of conditions. `Ref('field')` compares with a field of this
  record (eq, ne, gt, gte, lt, lte); the page reads it from the saved record. Paths and child-row
  filters are refused.
- **Charts** use only measures declared in the other model's `Meta.measures`, without `model=`
  (model-level). Up to four. They read the aggregate route with the same filters, so they count
  only records the person may read, and they draw like a report chart.
- **Html** keeps to the rich text allowlist: paragraphs, h2 and h3 headings, lists, quotes, code,
  strong, em, links and line breaks. Scripts, styles, frames, forms and event attributes fail when
  the class is defined; anything else outside the list is dropped. Record values are always
  inserted as text, never as markup. `{{` and `}}` are literal braces. It is the app's own trusted
  text: never put user-entered HTML in it.
- **The automatic Related section** turns off for a model whose layout declares a `Related` block. Name
  `related` in `Meta.side_blocks` to keep it. A model without Related blocks keeps it, as before.
- **Permissions.** Related rows come from `GET /api/{model}` with the block's filters and
  `[link, "eq", <record id>]`, and charts from `GET /api/{model}/aggregate`, so row scopes, field
  permissions and filter checks apply as for any list. `/api/schema` leaves out a Related or Chart
  block the role cannot use (the model, its Link, a filter field or every measure unreadable) and
  cuts Related columns and order to readable fields.
- **Loading.** A block asks for its rows when it first scrolls into view, and a save of the
  record loads shown blocks again. A related record and a chart need a saved record, so a new
  record shows only its sections, tables and Html.
- **Side panel and phones.** A list's side panel shows the same rows, less what `Meta.panel` hides,
  and the side column opens from the drawer button.

`/api/schema` sends every model's page as `record_layout`: `{"blocks": [...]}`, every block in
drawing order, each with its `kind` (`section`, `table`, `related`, `html`, `chart`), its stable
`name` and `"main": true` or `false`. Several blocks may be main; they come first. A `table` block
that is not main carries `collapsible` and `collapsed`. Sections keep `label` (their name) and their
fields in `layout`, where a main group has `"main": true` and a titled one `"heading": true`. A client
that ignores the new keys still gets a usable order. The Playground's Employee page uses every block
type.

## Compact record page

Every record page is compact: cards at the top, the main zone (every `Main` block, open), and every other
block as "more information". There are no tabs. Without `Main` the first section is the main zone, and a
model without `Meta.layout` puts every field in it, in declaration order, followed by its Tables.

```python
from evlet import Count, Currency, Main, Model, Related, Section, Sum

class Shipment(Model):
    class Meta:
        cards = ('total', 'parcels', 'weight')          # up to five derived values
        measures = {'parcels': Count('parcel', link='shipment'),
                    'weight': Sum('weight', model='parcel', link='shipment')}
        layout = (
            Main(('title', 'carrier', 'status')),   # the main zone: fields,
            Main('stops'),                          # then a Table
            Section('Charges', ('declared', 'fee', 'total'), description='What it is worth and costs.'),
            Section('Notes', ('notes',), collapsed='empty'),
            Related('parcel', label='Parcels'),
        )
```

- **`Meta.cards`** names zero to five derived values: fields with `compute=`, `fetch=` or `query=`
  (stored or `stored=False`), fields `derive()` sets (`derived=True`), and per-record
  measures (`Meta.measures` with `model=` and `link=`). A card shows a field the same way whichever
  of these fills it: money with its currency's places and symbol, other values as the form shows them. A
  count reads as a plain number, never money. A sum of money whose code each record takes from its own
  fields (`currency=` naming a field or a Link) shows without a symbol, since no one code covers it. A
  stored field people fill in, a hidden field, a model-level measure, an unknown name, a name given
  twice, more than five, or a name that is both a field and a measure fails when the registry is
  built. Cards are for root models, not Table rows. `/api/schema` sends `cards` as a list of names,
  like `key_fields`, cut to what the role reads: a field it can read, a measure whose fields it can
  read. Without `Meta.cards` nothing changes and the summary strip works as before.
- **`Main(...)`** blocks are the main zone (Record layouts): groups of fields in a grid,
  and Tables. An untitled group has no heading; where a name is needed (`Meta.panel`, Controls, Form
  layout) the first is named by the model's label, so a section cannot share that title.
- **`Section(..., description=...)`** adds a line of text under a section's title. Any layout can use it.
- **More information.** Every `Section`, `TableSection`, `Related`, `Html` and `Chart` shows as a row
  that opens and closes, closed at first, with a one-line summary while it is closed.
- **Header and side column.** The header has the title, the status badge (the State with `show="badge"`, and
  `Meta.status`), a lock while the record can't be changed, and the actions; under the title a muted line with the
  first two key fields that have a value. A State with `show="bar"` draws the stage bar above the key cards on the
  full page and the badge in a side panel; `show="none"` draws neither.
  A model whose schema names a record image (`image`, a field of type `image`) shows it left of the title, a round
  avatar for a person and a square thumbnail otherwise, in place of the icon tile; without one, nothing shows. `Meta.key_fields` keep every other use (search, reference labels, lists, board cards,
  connectors); on a compact page their values show in the form itself, not in the header or the side column.

`/api/schema` sends `record_layout` as `{"blocks": [...]}` (the `compact` key of 0.3 is gone: every page
is compact). Each block has `"main"`; a Main group of fields is a `section` block and a Main Table a
`table` block, and the section in `layout` has `"main": true` too (`"heading": true` with a title). A
section with a description has `"description"`. A client that ignores these keys shows the blocks
in order. The Playground's Project uses it.

The record page draws it on a record's full page and in a list's side panel (the same view, narrower there):

- **Key cards** for `Meta.cards` replace the summary strip: number cards above the white card, the same thin stat
  cards as a list's measures, each a field's label over its value, spaced as on the list page. A wide record puts
  them in one row. A narrow one (a side panel, a phone) puts them two to a row, three when there are three; an odd
  last card takes the whole row, and long values wrap rather than being cut short. A model without `Meta.cards`
  keeps the summary strip. `Meta.panel_summary = False` hides them in a side panel.
- **Locks show once.** A record its state locks, or one the role can't change, says so in its banner or with the
  lock in its header; its fields carry no lock of their own. A field that is read only while the record can still
  change keeps its "read only" or "locked" hint. The row editor of locked lines does the same.
- **One white card** holds the rest of the record: the state banner strip at its top, the Main area and more
  information, separated by thin lines.
- **The main zone** has each Main group of fields in a grid of four columns (three, two, then one as the record's own width narrows), edited in place, under its small heading when it has a title, and each Main Table: each with its title, a muted row count, Add on the right and two small buttons, Focus (the table takes the content area; Esc leaves it) and Columns, and a light dashed box
  while it has no rows. A row's Edit opens the row editor in focus view: the rows as a list beside one form for the
  row, laid out by the row model's `Meta.layout` with the same rules: its Main groups (without one, its first
  section) open as grids and its other sections as "more information" rows. A
  table that takes section rows groups its lines under them, each with its own sums ([UI framework](../reference/ui-framework.md)).
- **More information** lists every other block as a row: the title, the section description and a chevron on the
  left, the content on the right. Closed, a Section shows its values on one line ("Label: value · Label: Not set · ...",
  cut with an ellipsis), a Table its row count and a Related block its record count. Sections and TableSections start
  as `collapsed` says, the other rows closed, and the person's choice is kept, as for any Section. Related records the layout does not list
  are a row here too.
- **The side column** has Attachments and Activity. Its note box has a slim toolbar: bold, italic, bulleted
  list, link and Mention. In a narrow window or a side panel it is a drawer behind a button, so the record's
  content always comes first. The record footer sits under the card.

## Layout metadata

`Model.Meta.layout` groups visible fields without referring to browser components:

```python
class Meta:
    layout = (
        ('Project', ('title', 'customer', 'status')),
        ('Planning', ('budget', 'progress', 'starts_on')),
        ('Notes', ('notes',)),
    )
```

Use at most eight groups and list each visible field at most once. Visible fields a
layout leaves out follow in an Other group, in declaration order. A field listed twice,
or an unknown or hidden name, fails registration with a message naming it. The default
is one Details group.

### Collapsible sections

A plain `('Title', fields)` group always shows. Use `Section` for a group people can open
and close from its heading:

```python
from evlet import Section

class Meta:
    layout = (
        ('Project', ('title', 'customer', 'status')),
        Section('Planning', ('budget', 'progress'), collapsed=False),  # starts open
        Section('Schedule', ('starts_on',)),                         # starts closed
        Section('Notes', ('notes',), collapsed='empty'),             # closed when empty
    )
```

`Section(title, fields, *, collapsible=True, collapsed=True)`. `collapsed` is where the
section starts: `True` closed (the default), `False` open, or `'empty'`, closed when every field in it is
empty on an existing record and always open on a new one; on a new record a section that holds a
required field starts open. A section with `collapsible=False` always starts open. Any other value is
ignored with a warning naming the model and the section, and the default applies. The group rules above apply to sections too; Other is a section that
starts closed.
`collapsed` is only the starting point: each person's own choice is remembered per model
([Collapsible sections](#collapsible-sections)). Each layout entry in the UI schema carries
`collapsible` and `collapsed` (`false` for plain groups). Controls can change both per
section ([Controls]). `Section(..., panel=False)` leaves the section out when a
list opens the record in its side panel ([What a side panel shows](../reference/ui-record-page.md#what-a-side-panel-shows)).
`Section(..., description="...")` adds a line of text under the title, sent as `description` on the
layout entry; it must be nonempty text. `Main(...)` blocks make the main zone of a compact record page,
always open, and `TableSection(...)` places a Table as a closed row.

### Field order

`Section(..., flow="rows" | "columns")` sets how a section's fields are ordered on screen and
for Tab. `"rows"`, the default and the only order for a plain group, fills across, then down.
`"columns"` goes down the left column, then the right; a full-width field (long text, or
`width: 12` in Controls) ends the run like a section break, and the next run starts below it. The
browser puts fields in the DOM in this order, so Tab, screen readers and a phone's single column all
follow it. Each UI schema layout entry carries `flow`.

Layout is presentation only: it does not change migration checksums.

## How sections open and close

Every section of more information is a row that opens and closes from its
title: a real button with `aria-expanded` and `aria-controls`, so Enter and Space toggle it, and Tab
skips the fields of a closed row. A closed row shows its values on one line, and a badge with the number
of fields that have errors. The main zone never closes. (`FoldSection`, with "3 of 5 filled", remains
in the component library for forms of your own.)

- **Starting state.** The app's `collapsed` value (closed unless it says otherwise), unless the person chose:
  on a new record a row that holds a required field starts open. Open and closed are
  remembered per user and model in their browser preferences, by the row's name, and the record page
  and the side panel share them.
  Reset layout in the record's More menu forgets those choices.
- **Phones.** Below 760 px, collapsible sections after the first start closed unless the person's
  saved choice says otherwise. This is the default behaviour.
- **Errors and focus.** A field error opens its section. A refused save opens every section with an
  error, then scrolls to and focuses the first one. A `#field` address
  (`/app/project/01hc1sd9vc1ye#starts_on`) opens that field's section and focuses it; code can do the
  same with `revealField(root, name)`.
- **Same everywhere.** New, read-only and locked records fold the same way, on the page and in the side
  panel. Print and PDF show everything: the browser's print style opens closed
  rows (sections, Tables and Html; a Related or Chart row prints once it has been opened), and the
  server's print designs never use the form layout.
- Height animates only when the device does not ask for reduced motion.

## Tab order

The DOM order of a form is its visual order, and nothing uses a positive `tabindex`. A section with
`flow="columns"` lists its fields down the left column, then the right, so Tab goes the same way.
Tab skips values that can't change (read only, locked or calculated); a click still focuses them,
showing why, and screen readers read them. A record page has no tabs.

A child table is one Tab stop. Tab from the field before it starts editing its first editable cell
(Shift+Tab from the field after it, its last), past the table's bar, header and row controls; an
empty table lands on Add row, where Enter adds a row. Inside, Tab and Shift+Tab move between
editable cells, Tab past the last cell reaches Add row, and Shift+Tab before the first leaves the
table. The other controls stay reachable from the cells: ← from a row's first cell focuses its
checkbox (Tab then reaches its move and Edit buttons, → comes back), and ↑ from the first row
focuses Select all, from where Shift+Tab reaches the table bar's Focus and Columns (↓ comes back). On a
record page the Focus and Columns buttons by the table's title are for the mouse and take no Tab stop,
as does a Link field's ↗ arrow; Tab goes from field to field.

With rows selected, Enter in the table (not while a cell is being edited) is Delete. Delete, by key or
by the button, asks first: the dialog's Delete has the focus, so a second Enter confirms, and the
toast that follows has Undo.

Search results (a Link's dropdown and the records in ⌘K search) mark the part the typed text matches
with a light accent tint: the text itself, or else its characters in order, as the search ranks them.

## Focus on new forms

A new record (the full page `/app/<model>/new` and the side panel) and a prompt focus their first
editable field when they open, so typing can start at once. The field is the first one in screen
order that shows and can be edited: read-only, calculated, hidden and locked fields are skipped, and
so are the fields of a closed row. The main zone comes first, then the sections in the order the
layout shows them. The rules:

- An existing record never takes the focus on open, so keys and scrolling stay where they were.
- Touch devices (no hover, or a coarse pointer) skip it, so the on-screen keyboard does not open.
  Dialogs there focus the dialog itself rather than its first field, for the same reason.
- A focus the person moved while the form loaded stays where it is.
- Restoring an unsaved draft, or starting fresh, focuses the first field again; the values do not
  change.

The choice goes through `initialFocusField(model, layout)` in `ui/autofocus.ts`. A model's
`Meta.focus` (on a model or a prompt) wins when that field shows and can be edited in an open section;
otherwise the first such field gets the focus, as above.

A focused field shows a solid 1 px accent border, with no glow; a field with an error keeps its rose
border when focused. Buttons and other controls show a solid 2 px accent outline.

**Enter moves to the next field** (Settings, Appearance, off by default) makes Enter go to the next
field of a form and Shift+Enter to the one before, skipping fields that can't change. It never
applies in long text or rich text, on buttons, or while a picker or list is open, and Ctrl or Cmd
Enter still saves. On a saved record, where each value saves on its own, Enter keeps saving the value.

