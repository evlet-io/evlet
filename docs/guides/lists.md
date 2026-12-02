# Lists

Every model gets a list. Its tabs, cards and filters come from the model's `Meta` options and
each person's choices.

## List tabs

A list shows a row of tabs above the toolbar: All, then one tab per value of one field, each with
its count. `Meta.list_tabs` names that field and `Meta.list_tab` names the tab the list opens on.

```python
class Employee(Model):
    status = Select(["active", "left", "on_leave"], default="active")
    department = Link(Department)

    class Meta:
        list_tabs = "status"     # a State, Select or Link field
        list_tab = "active"      # the tab the list opens on; "all" is the default
```

- **Which field.** A State, Select or Link field. Any other field, or a name the model does not
  have, raises `ValueError` when the registry is built. Without `Meta.list_tabs` the model's State
  drives the tabs, as before; a model without a State has none. `list_tabs = None` turns them off.
- **The default tab.** For a State or Select, `list_tab` is `"all"` or one of the field's values,
  checked at definition. For a Link it is the linked record's title (or name), found when the page
  loads; if this person can't read such a record, the list opens on All. `list_tab` without tabs
  raises `ValueError`.
- **How they look.** Each tab is a pill: a small dot in the value's colour (the State step's `color`, or the
  Select's `colors`, as the list's badges show it; All and Link tabs have none), the label and a count chip.
  The open tab sits on a light accent fill with a solid chip. Tabs that don't fit the card's width go in a
  dashed **More N** button at the end of the row (N: how many are in it), whose menu lists them with their
  dots and counts; the open tab always stays in the row. The list's search box (240 px) ends the same row,
  after More; the row under it keeps the filter chips and the record count. On phones (760 px and under) the
  search box comes first, on its own line above the tabs. The title row (name, Filter, New and the app's
  buttons) is unchanged.
- **Link tabs** show the most used values, at most 8, most used first, each labelled with the
  linked record's title. The filter finds the others. A record a link opened with `?tab=` keeps
  its own tab even when it is not among them.
- **Counts** come from `GET /api/{model}/list_tabs?filters=...&q=...`, which answers
  `{"field", "total", "items": [{"value", "count"}], "more"}`. They follow the list's filters
  and search box, but not the tab itself, and only count records the person may read (row scope).
  Records without a value count in All only. Filters on fields the role can't read are refused.
- **Who sees them.** `/api/schema` gives `list_tabs: {"field", "kind", "default"}` only to roles
  that can read the field, and for a Link only when they can read the linked model without a row
  scope (counting by it would reveal records they can't see). Others get no tabs, and the counts
  route answers 403.
- **The address.** With no `tab` in the address the list opens on the default tab. Choosing
  another, All included, puts it in the address (`?tab=all`), so a link or a reload keeps it.
  A tab the address names when the list opens stays there, the default one too, until another is
  chosen. Clear filters goes back to the default tab. A tab with no records and no search or filters
  offers Show all instead.
- **Controls.** The list view sets both for an instance ("Tabs by" and "Opens on",
  [Controls]).

The Playground's Projects list opens on Active, with tabs for Planned, Active and Done.

A record's State (the field is always `docstate`, labelled "Status" unless it declares a label)
shows as a coloured badge on the title's line by default, with its moves on the
header's split button; `State(..., show="bar")` draws the stage bar instead, for pipelines, and `show="none"`
draws neither. `Meta.status` adds a status badge for a Select the system sets, such as a
payment status, coloured by `Select(..., colors={...})`. Badges and bar steps offer only the
moves this person may take now; everything else is plain text. Lists draw the same badges.
Step colours come from `State.Step(color=...)`; a final step coloured `rose` reads as cancelled. The
badge wraps with the title in the side panel and on a phone; the bar scrolls sideways there.
See [How a state and a status show](states-and-moves.md#how-a-state-and-a-status-show).

Related records (`Meta.relations`) show in the Related section after "more information". It is always
open and holds one badge per relation, with its label and count; the record page lists no related rows
itself. Nothing is asked for when a record opens: the counts come from one read when the section first
scrolls into view (at once in a browser without IntersectionObserver), and a save of the record reads them
again. A badge opens a dialog with that relation's records: twenty a page from
`GET /api/{model}/{id}/related/{relation}`, with a small pager ("1–20 of 30"), columns as the related list
shows them (scrolling sideways when they are wide), and a search box that asks `GET /api/{related model}` with
the same Link condition and `q`. Clicking a row opens that record. **Go to list** opens the related model's
list filtered to this record (`?f=[["customer","eq","<id>"]]`), shown as a filter that can be removed; it is
left out when the role cannot filter that list on the link. **New** opens the related model's new form with
the Link filled in (`/app/order/new?customer=<id>`), and only shows when the role can create that model.

## List card

The page's title, its stat cards and the breadcrumb sit on the grey main area. Under them, the list's
tabs and search box (one row; a list without tabs has the search box in its toolbar), its toolbar and its table are
one white card, with a 1 px border, 6 px corners and a light shadow
(`0 1px 2px`, `--shadow-sm`). The title row's primary New button has the same corners and shadow. Scrolled
up, the card sticks 12 px below the top of the main area and fills the visible height down to 16 px
from the bottom: the title, summary and stat cards scroll away, and the card's tab row, toolbar
and the table's header row stay in view. Only the table's body scrolls inside the card, down and
sideways; the page never scrolls sideways. The pinned columns, column resizing, the pager (at the foot
of the card) and the bulk bar work as before. The loading lines and the empty states show inside the
card. The board sits in the same card, which keeps the board's own height and does not stick.
On a phone the card scrolls with the page and the table is as tall as its rows.

**Phones** (up to 640 px, `PHONE_LIST` in `app/list-page.ts`) show a list's rows as stacked cards instead of
the table: the title and the first amount, then the document number and the State badge, then two more key
fields (`Meta.key_fields`, else the first visible fields). A card opens its record as a row does. A record page
there reads in one column, whatever its main column's width step. Wider screens keep the table.

A record opened in the list's side panel is its own white card beside the list card, about 13 px
apart, with its own border and 4 px corners; it is not a drawer against the window's edge. Both cards
fill the visible height and each scrolls inside: the table's body in the list card, the record in its
card, whose header (the title, its status and Expand and Close on one row) is at its top. The
divider between the cards still resizes the panel. When the panel covers the list (a narrow window,
a phone) it fills the main area as before. The docked filter panel is a card the same way.

While rows load (the first load, a tab, a search), a list with no rows to show yet shows loading
lines, and the board shows them until its first load. The empty state ("No projects in this tab",
"No projects yet") shows only after a load found nothing.

## Standard filters

Fields marked `standard_filter=True` ([Fields](../reference/fields.md)) show as small inputs in the list's
filter row, so people filter by them without opening the filter panel. Each input is the field's own control: a record picker for a Link, a choice list for a
Select, from and to date pickers for a Date, a text box for text and a checkbox for a Boolean. A value
adds one filter row with the field's default condition, as the panel would: equals for a Link or a
number, the choice for a Select, between for a date, like for text, and "is yes" for a checked Boolean.
The inputs sit first in the filter row, under the list's tabs and just above the column headers,
followed by the chips of the other filters and Clear filters; the record count stays on the right. The
row is always one line: what does not fit ends in **+N more**, which opens the filter panel. A phone
shows two items at most before it. A model with standard filters always shows the row, so the inputs
stay in reach with no filter set. Keep them to a couple of fields per model, such as the project on
tasks or the customer on invoices. The row combines with the other filters (AND),
counts on the Filter button, goes in the address (`?f=`) and in saved filters, and clearing the input (or
Clear filters) removes it. The input already shows it, so it is not repeated as a chip; a filter on the
same field with another condition, set in the panel, still is. A model with no such field shows no inputs. A State cannot be one; the list's tabs filter
it. The Related dialog on a record page shows the related model's standard filters too, without the
Link that points back to the record.

## Filters

A list's Filter button (with a count of active filters) opens the filter side panel, docked
beside the list inside the page, like the record side panel. There is no overlay and no
backdrop: the list narrows and stays usable, and the panel fills the height to the bottom of the
screen. On a phone it is a full-width sheet in the same place. The filter panel and a record's side
panel are never open together. Opening a record in the side panel closes the filter panel; the
filters stay applied and the Filter button keeps their count. Closing that record (Close, Escape or
Back) opens the filter panel again, without moving focus. Filter, while a record is open in the
side panel, closes the record first, so unsaved changes ask as when leaving it (see Unsaved
changes); staying on the record keeps the filter panel closed. The panel has two parts, each
scrolling on its own. The larger top part lists **every field the role can filter on**, in the
model's field order and then each child table's under its name, one line each: the field's name,
its condition and its value input, ready to fill in. Only a field with a value (or a condition
that needs none, such as "is yes") filters, and every one must match (AND); its line shows in
bold and gets a clear button. A **Find a field** box at the top narrows the lines to the fields
whose name has all the words typed; the panel draws at most 60 lines at a time, so a model with
hundreds of fields stays quick. Opening the panel moves focus to that box; Escape closes the panel
and returns focus to the Filter button. The bottom part holds **Saved filters**: name the current
filters and Save keeps them; choosing one applies them (the current one is marked); the trash
button deletes it. Saved filters keep the filters in the same form as `?f=`, per person on the
device (browser storage, like a report's saved views), up to 20 per list.

Each field starts with the condition its type is mostly filtered by, and the condition list can
change it: equals for a Link, a number or currency; the chosen values for a Select; is yes or is
no for a checkbox (a checkbox shows "Any" until one is chosen); between, a from and a to, for a
date or a date and time; like for text.

Conditions follow the field type: text has equals, not equals, like, not like, is set, is not
set, in and not in; numbers and currency have =, ≠, >, ≥, <, ≤ and between; dates have on,
before, after, between and a timespan (today, this week, last month and so on, in GST); links
have equals, not equals and in, with the record picker, which lists only records the person can
read; selects have in and not in, as ticked choices; checks have is yes and is no. Not equals,
not in and not like also match empty values. The value inputs are the form's own controls (the
custom select, date pickers, currency input).

Rows on one child table form a group with a choice: "Any Prices row meets all of these" (one row
must meet every condition) or "No Prices row meets all of these". Active filters show as
removable chips above the list, with Clear filters. The rows are kept in the address (`?f=` as
the server's filter list, with a timespan kept by name), so a filtered list can be shared and
survives a reload; links from before the builder (`?f={"stage":"open"}`) still open. A row that
has no value yet is not sent. The server checks every field, condition and value again and
refuses fields the role cannot read. The Playground's Items list (about 200 fields, with
prices and barcodes tables) shows the builder at scale.

There is no OR group between rows, because the server combines filters only with AND; and there
are no saved filters yet, because Evlet has no place to keep them. The list tabs
([List tabs](#list-tabs)) stay above the toolbar.

