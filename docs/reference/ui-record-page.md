# The record page

How the record page behaves: where the cursor starts, the title row, duplicating, the side
panel and unsaved changes. [Record layouts](../guides/record-layouts.md) shows how a model
declares the page.

## Where the cursor starts

`Meta.focus` names the field a new record's form puts the cursor in:

```python
class Invoice(Model):
    class Meta:
        focus = 'customer'
```

It must be a visible field that people fill in: stored, not hidden, not read only, not calculated
(`compute=`, `query=` or `fetch=`), not a `Table` and not a `Sequence`. Anything else fails when the
registry is built with a `ValueError` that names the model and the field, such as
`Invoice.Meta.focus: total is calculated; name a field people fill in`.

`/api/schema` carries it as `"focus": "customer"` on the model entry, only when it is set. Like
`key_fields`, it is left out for a role that cannot read the field. It is display only and never a
permission. Without it, or when this role cannot edit the field, the browser puts the cursor in the
first editable field. Prompts take the same option as `Meta.focus` ([Prompts and bound records](../guides/prompts.md)).

## Record title row

A record opens with one title row under the breadcrumb: the model's icon on a tinted square tile (a
person's avatar for a person model), the title, and the status badges on the title's line. On the
right, centred on the row, are up to two outline buttons (the model's actions, then Ask
Eva), the main move as a solid split button, and More. The split button runs the first move this
person may take now; its chevron lists the other moves, and with one move there is no chevron. A
model without a State or lifecycle has no split button. Everything that does not fit, Print and the
record's own items (Copy link, Duplicate, Delete) are in More. A muted subtitle under the title has the
first two key fields with a value; a line under the row says when a name or number is still to be assigned. A new record's row has Cancel and Create instead. In a side panel the row keeps one outline
button, and when the header is narrow (a side panel, a phone) the buttons wrap onto their own line
under the title. Records are edited in place, so there is no Edit button.

## Each fact once on the record page

A record page shows each value once per view. The header has the title, the name, the State and, as its
subtitle, the first two key fields the primary area does not show. The key cards (or, without them, the summary
strip) have calculated values and per-record measures the header doesn't show; with nothing left, there is no strip.
The form of a saved record leaves out what the header and the cards or strip show: the title, name and State, a
record name or number this person cannot edit now, because it is read only or locked by its state (the breadcrumb,
or in a side panel the subtitle, shows it; an editable one stays in the form and the header does not repeat it), and the cards' or
strip's fields. While a side panel hides the cards or strip (`Meta.panel_summary = False`), the form keeps their
fields. So a section left with only such fields, such as Other holding the number, does not show. A new record's
form keeps everything. Related records are a section of their own below the record's card, under the
same grey heading but with no frame or rules, and a little space above it so it does not read as part of the form. The section is always open and never folds: each relation is a badge with its name and a small count;
the names come from the schema at once, and the counts show a placeholder until one read counts every relation
(`GET /api/{model}/{id}/related`, [relations](../concepts/model-meaning.md#relations)), sent once the section first scrolls into view. A badge opens
a dialog with that relation's records: a search box, twenty rows a page with a pager, rows that open their record,
**Go to list** for the related list filtered to this record, and **New** (when the role can create) for a new
record with the Link filled in from the address ([Lists](../guides/lists.md)). The record's own
values always paint first: the per-record measures of the key cards or summary strip are asked for after that,
and each such card shows a pulsing placeholder until its number comes, as a card with a linked record does
until its title comes. Counts and measures only read; a save asks for them again. A slim footer under the form has
Created and Modified (who and when), the record ID with a copy button, and a Copy link button for the
record's address; More has Copy link and Copy record ID too, and More > Duplicate starts a copy
([below](#duplicate)). The side column is 370 px wide.

## Duplicate

The More menu of a saved record has **Duplicate** (Alt+Shift+D, ⌥⇧D on a Mac), on its page and in a
side panel. It shows only when the role may create records of the model, as the list's New button
does: not on a read-only model (`Meta.api = 'read'`) or for a role without create. Ledger models
have no record page. When the server provides it, `"duplicate": false` on a model's schema entry
turns Duplicate off for that model (no menu item, and Alt+Shift+D does nothing); without the key
Duplicate is allowed.

Duplicate opens a new, unsaved record of the same model where the source was: on the page, or in
the side panel. Its form is filled in from the saved record, held in memory (never in the address),
with a banner "Copied from ... Nothing is saved until you select Create." Nothing is saved, and no
number is used, until Create, which sends a create (POST) like any new record.

- **Copied:** the visible, stored fields the role may write, and the rows of every table at every
  depth, without their ids, so they are created new on save. Values of a locked or posted record
  are copied too: duplicating a Done project gives a new Draft project with its fields.
- **Left out:** the id, the name or number the server assigns (the naming field, Sequence fields),
  the State (the copy starts in the default state), calculated and read-only fields (they
  recalculate), fields the role cannot write, files and the Activity. Fields marked `unique` are
  left empty, and the banner names them: "Unique fields were left empty: Code." When the server
  provides it, `"copy": false` on a field or on a Table entry leaves it out too; without the key it
  is copied. A field left out starts as on any new record (empty, or its default), and a table left
  out starts with no rows.
- **Fetched again:** a field whose value comes from a linked record (`initial=F("item.description")`,
  a unit from `item.sale_unit`, a currency from the customer) is not copied: the new record reads it
  from the linked record as it is now, as when the link is first chosen. A value someone changed by
  hand in the source is fetched again too. The link itself, and values typed into plain fields (a
  quantity), are copied.
- **Saved values.** Duplicate copies the record as saved; edits not yet saved stay with it, and
  leaving it asks or keeps them as usual.
- **Calculated before it shows.** On a model whose `derive()` sets values (`derived=True`), the copy goes
  to `/api/_draft/<model>` once as it opens, and the form shows with what the server works out: each
  line's derived values (unit steps, prices) next to the copied quantities, which stay as copied. A new
  record that the address fills in (`/app/<model>/new?customer=...`) does the same. A blank new record
  sends no such request, and an outcome's new record arrives calculated already
  ([Outcome](../guides/prompts.md#outcome)).
- **Cursor and title.** Nothing is added to the title. The cursor starts where it does on any new
  form: `Meta.focus`, or the first editable field.
- **Unsaved.** The copy has values, so it counts as unsaved from the start: leaving it keeps it as
  an unfinished new record or asks, as described in [Unsaved changes](#unsaved-changes). It does
  not automatically offer to restore an earlier unfinished draft; a review link opens that draft
  separately so the copied values stay intact.

Only the main area scrolls, on every page: the sidebar and the top bar stay in place. On a record
page the side column stays in place too while the main column scrolls, and scrolls on its own when
it is taller than the window. In narrow windows and on a phone it sits under the main column and
scrolls with it.

A record page has no tabs: every record uses the [compact record page](../guides/record-layouts.md#compact-record-page).
Its content comes first; Activity is in the side column, which a narrow window opens as a drawer.
The side column folds before the sidebar: at 1380 px and under it is a drawer, and the sidebar
becomes one at 1220 px, so as the window narrows (or zooms in) the page gives up its right edge
first, and the column stays folded once the sidebar has left. On a wide page a round button on
the side column's edge folds it away; folded, a button named after it ("Activity", or
"Attachments") at the end of the breadcrumb row brings it back, the same button that opens the
drawer in a narrow window. The choice is kept per user in the browser
(`evlet.<username>.sideCollapsed`), like the sidebar's.

Two options change this per model:

```python
class Project(Model):
    class Meta:
        summary = False                              # no summary strip
        side_blocks = ('related', 'files')           # keep the automatic Related section and the attachments
```

`side_blocks` takes `key_fields`, `related`, `files` and `info`, each once. On the record page `files`
keeps the attachments in the side column (without it they go), and `related` keeps the automatic Related
row when the layout lists related records itself; `key_fields` and `info` are accepted and change nothing
(key fields are the subtitle, record info is the footer). Anything else, or a `summary` that is not True
or False, fails when the registry is built.

## How Duplicate copies

A saved record's Duplicate action opens a new, unsaved record filled in from it. Saving it is an
ordinary create: the server copies nothing itself and checks the new record as any other, so
required, unique, row, field and action rules all apply. The browser copies the values a person
could type and the rows of each `Table`. It leaves out what Evlet sets: the id, the name or
document number, `Sequence` numbers, the State, calculated and read-only values and the record
times. On a model with `derive()`, the copy is sent to `/api/_draft/<model>` once as it opens, so
derived values show before the first edit. A field whose `initial=` reads through a Link is not copied:
it is fetched again from the linked record as it is now. Two options steer it:

```python
class Invoice(Model):
    reference = Text(unique=True, copy=False)   # a duplicate starts with an empty reference
    lines = Table(Line, copy=False)             # and without these rows

    class Meta:
        duplicate = False                       # or: no Duplicate action on this model at all
```

`copy=False` works on any field (a `Child` row field too) and on a `Table`. The schema carries
`copy: false` on that field or `children` entry, and `duplicate: false` on the model, only when
they are off. A value that is not True or False fails with a `ValueError`: for `copy=` when the
field or `Table` is defined, for `Meta.duplicate` when the registry is built. Duplicate shows only
to roles that may create the model (the schema's `permissions.create`). Both options are display
only: they never change storage, migrations or permissions.

## How a record's lifecycle reads

The State in the schema decides how a record's state is drawn, never the state's name:

- **Cancelled**: a `final` step coloured `rose` (`State.Step("void", color="rose", lock=True, final=True)`).
  In every list (the table, the narrow list beside a panel and the board) its
  first cell is struck through in grey after a ban icon and the row is muted a little; its status badge keeps its
  colour. On the record the title is struck through in grey, the State reads as red "Cancelled" text with a ban
  icon (no pill), and a soft red strip says "Cancelled on 09-11-2026 by sara. Reason: ...", from the newest move
  into that state in the activity (its remark, or a text value the move asked for). Without an activity the strip
  says only the state.
- **Locked**: any other `lock=True` or `final` step, such as Confirmed or Done. A step that declares a colour keeps
  its coloured pill, with a small lock in place of the dot, on the record, in the State column of lists and as the
  mark on board cards; a step without a colour shows a lock and the state's name in grey. A separate
  `Meta.status` badge after it stays a soft pill ("Paid").
- In lists (the table, the narrow list beside a panel and board cards), a small muted icon before the first value
  says the same: a ban for cancelled, a lock for locked or final (on a board card, a locked step with a colour shows
  its small coloured pill with the lock), a pencil for a draft; only cancelled rows are
  struck through and greyed. A list of a model with a State keeps the icon's room on every row, so the first
  column stays aligned.
- **Draft**: the state a record starts in (the State's `default`, else its first state) while not locked: a dashed
  pill with a pencil.
- Any other state keeps the coloured pill. The badges still open the moves this person may take.

Without the `cancelled` list a `final` state that is not red (or a model without colours) reads as Locked, since it
may as well be a closed or won record.

## What a side panel shows

A list that opens records in a side panel (`Meta.open_in = 'panel'`, or the Controls list view)
can show less of each record than the full page. Each app decides which parts:

```python
class Ticket(Model):
    notes = LongText(panel=False)            # this field stays on the full page
    lines = Table(Line, panel=False)         # so does this table

    class Meta:
        open_in = 'panel'
        layout = (Section('Ticket', ('subject', 'owner')),
                  Section('Internal', ('audit_note',), panel=False))   # and this section
```

`panel=False` works on a field, a `Section` and a `Table`. `Meta.panel_summary = False` leaves out the
summary strip, or on a compact page the key cards (`Meta.cards`); the full page still shows them:

```python
class Meta:
    cards = ('total', 'parcels')
    panel_summary = False                   # key cards on the full page only
```

For a model where only a few parts
matter in the panel, `Meta.panel` names what to keep, in order, and hides everything else:

```python
class Meta:
    panel = ('Ticket', 'related', 'info')   # a section, the Related section and Record info
```

Names are section titles, field names, `Table` field names, the record's parts (`activity`,
`details`, `related`, `postings`), `summary` (the summary strip) and the side blocks
(`key_fields`, `files`, `info`). Naming a section keeps all its fields; naming a field keeps its
section with only that field; `details` keeps every section. The schema sends the hidden parts and
Table fields as the panel's `tabs`. A section or field of the same name wins over a part or block. When both
are given, `Meta.panel` wins over the flags (it keeps the strip or cards only when it names `summary`). An unknown
name, a name given twice or a flag that is not True or False fails when the registry is built.

- **Display only.** Hiding is never a permission: the API, row, field and action checks are
  unchanged, and the full page shows everything.
- **A new record can always be saved.** A required field that is empty on a new record shows in
  the panel even when it is hidden.
- **The full page is one click away.** When the panel hides anything, a line under the record says
  so with an Open full page link, as well as the panel's Expand button.
- **One view.** The full page and the side panel draw the same record view (title row, banners, the compact
  card, side column and footer); `Meta.panel` only filters it. The view is responsive to its own width, not the
  window's: in a narrow frame (a side panel, a narrow window) there is no side column, and the drawer button at the
  end of the breadcrumb row (in a panel, the title row, before Expand and Close) opens it. A layout change therefore
  applies to both.
- **The panel header.** The record image (when the model has one), the title, the status badge (also for a State
  shown as a bar: the panel has no stage bar), a lock while the record can't be changed, then the drawer button,
  Expand and Close. Under the title a muted line has the record's number and, on a compact view, its first two key
  fields with a value ("Desert Rose Retail · 08-11-2026"). While the panel covers the list, a line above it has
  the Back button instead of Expand and Close.
- **A compact record in the panel is one white section**, like a document preview: the header, a thin line, the key
  cards as plain label-over-value pairs, the Main fields two to a row and its tables, then more information. No
  boxes inside it. It is the same view as the page, styled by the panel.
- Controls, Models, Form layout can change it per instance with the panel button on each section,
  field and part, and the Side panel card for the summary strip and blocks
  ([Controls](../guides/controls.md)).

## Records and concurrency

Authenticated record GET/PATCH responses include ETag headers. The record view sends
If-Match on edits, deletes, moves and actions. A stale revision returns 409 and keeps
the draft. Clients without If-Match keep their behavior. Revision comparison happens
inside the same transaction as the mutation and includes permitted child rows.
Currency and decimal values stay exact strings. A Currency field shows its code from
`currency=` on the field: a fixed code, a field of the record, a field of a linked record or an
app setting ([Where a Currency field's code comes from](../guides/currencies.md#where-a-currency-fields-code-comes-from)). How each
code looks (a text or image symbol, before or after the amount) is the site's choice in Controls,
Currencies ([Currencies](../guides/currencies.md#currencies-in-controls)).
Selects, dates, date-times, times and durations open Evlet's own pickers ([Pickers](ui-components.md#pickers)).
A `RichText` field edits in Evlet's own rich text editor ([Rich text](ui-components.md#rich-text)):
at rest the record shows the formatted text (read only when the record is locked), and list cells
show its plain text. The Playground's projects have one, Brief.
An `Image` field ([Image fields](../guides/attachments-and-images.md#image-fields)) shows a small preview with
Upload (Replace once set) and Remove. The browser shrinks a large image and checks its type before
upload; the server checks both again. A new record's image is held until the record is saved.
List cells read "Image". `Meta.image` puts the model's `image` key in `/api/schema`, which the record
header (page and side panel) shows left of the title: a round avatar for a person, else a square
thumbnail, served by the attachments route. The Playground's items have a Photo.
A record's Activity, in the side column, writes notes with the same editor; typing `@` mentions a person, with a
warning when they can't open the record. The bell in the top bar opens the notification centre,
with the unread count kept live by the event stream ([Mentions](../guides/activity.md#mentions)). It is a
panel along the right edge under the top bar, grouped into Today and Earlier; a click anywhere else,
Esc or the bell closes it. A click on an item marks it read. Go to shows only when the person can
open the item's record, and opens it. While the panel is closed, new items slide in as popups at the
top right for a few seconds (longer while pointed at or focused); a click on one opens the panel.
Today the inbox holds mentions; other kinds show with a bell icon.

## Unsaved changes

Leaving a record with unsaved edits never saves it. Only Save writes the record. Leaving means
going to another page or record, closing the side panel, going back to the list, or hiding the
tab. On a saved record the form keeps the edited fields (and the changed child rows) on the
server, apart from the record, and shows "Unsaved changes kept, restore when you return". The
next time the person opens that record a bar offers "Restore" or "Discard". Restore puts the
edits back in the form as unsaved edits; Save is still needed. If someone saved the record in
the meantime, the bar lists each field both of them changed, with both values, and the person
keeps theirs or the saved one per field, or discards all of it.

While a record stays open, committed edits are kept after a 1.5-second pause, with one
active browser keep at a time per record. The small draft status distinguishes pending, keeping, kept
and failed attempts; failures offer Retry. Committed edits are kept even while another field is
being typed in; the status then says the text still in that field is not kept yet. Hiding the
tab attempts the same bounded operation. Moving rows and editing sections count as edits too. Existing-record drafts need a working
connection: there is no offline queue or implicit browser copy of their data. A mobile browser
that kills a tab before an acknowledged keep can lose those latest edits. Save before closing
when the status is not kept. The current draft format does not represent row reordering or
section edits; these explicitly ask the person to Save or keep the tab open rather than
claiming a partial draft is complete.

Kept drafts have their own version, separate from the record revision. A timed-out request may
still finish at the server, but cannot overwrite a newer acknowledged copy. The browser keeps
its expected version across retries; if another tab or earlier request changed that copy,
keeping pauses and the open edits stay intact. Keeping, saving or discarding a different
record, in any tab, does not count as such a change. Restore or discard an existing kept draft before
replacing it. Save and discard clear only the copy this view acknowledged, preserving a newer
copy from another tab. A keep that finishes while a Save is still on its way waits for that Save
and removes the copy it wrote once the Save has stored those edits, also when the view closed. These checks do not replace the record's normal Save version check.

A conflicting Save offers **Compare changes**. It reads the latest record separately and shows
both values for overlapping edits. Cancel or a failed read preserves the open draft. Applying
chosen values keeps them unsaved against the latest revision; Save still checks that revision.
Locked records, missing/unwritable fields and structural changes that cannot be restored block
automatic comparison. **Copy my changes** preserves the full update body for manual recovery.

An unsaved new record stays in the browser only, so no record is created and no number is used
until Save. Opening New for that model again asks "Restore your unfinished new ...?" with
Restore and Start fresh. Copies already kept remain reviewable when future keeping is turned off. Signing out, or another person signing in on that browser, clears it.

Create carries a request receipt so an explicit retry of the same values can recover a lost
response without creating the record twice. The receipt is kept with the new browser draft
before sending, when browser keeping is enabled and available. Restoring that draft restores
the receipt too. The browser allows retries for 23 hours; an expired receipt requires checking
the record list before starting fresh. Changed values, such as a field corrected after the server
refused a retry as invalid, are sent with the same receipt key: the server creates at most one
record per key, and when the lost first request did create one it answers 409 instead of creating
another. The receipt keeps the values first sent under its key beside the latest ones, so after
that 409 the browser sends the first values again under the same key; the server answers with the
record it created then, and the form opens that record as a successful Create would. A message
says the later edits were not applied. They are not lost: the corrected values become this
browser's ordinary draft of a new record (without a receipt), which New offers to restore, so they
can be compared with the opened record and applied to it. When browser keeping is off or full, the
message says the edits could not be kept. If the first values also get 409 (another lost retry
committed), the form says the record already exists, as before. A create that finishes after its view closed removes its kept
draft, so New does not offer to create that record again. There is no automatic retry. Without
browser storage, the form warns to keep the tab open and retry there. If an older kept copy
cannot be updated with the receipt, Create waits for an explicit restore/discard decision
instead of deleting that copy. Starting fresh while another tab is creating does not let its
late response remove the newer draft. Pending receipts count toward the browser draft limit;
other drafts cannot evict them, and their data expires with the configured draft retention.
Concurrent tabs can briefly exceed the entry count during admission; the existing copies remain
recoverable and further growth stops until one is resolved. Browser storage quota still applies.

Server entries are kept for 30 days (200 per person), browser ones for 7 days (20 per person);
an entry over 256 KB is not kept and stays only in the open tab. These are instance settings in
Controls, Jobs ([Unsaved changes](../guides/controls-models.md#unsaved-changes)). Only the person who left the edits
can read them: API keys, Eva, MCP, the Tool Engine, connectors, reports and exports never see
them.

`Meta.autosave = False` on a model keeps the "Discard your changes?" prompt for it instead (the
Playground's Payment does this). Each person can turn it off for themselves in Settings,
Appearance ("Keep unsaved changes when I leave a record"), which also deletes what was kept
([Settings](../guides/settings.md)).

| Route | What it does |
|---|---|
| `GET /api/_unsaved` | The person's limits, entry count and whether the setting is on (also `unsaved` in `GET /api/_settings/me`) |
| `PUT /api/_unsaved/<model>/<id>` | `{"changes", "base_revision"}`: keep the edits; answers `{saved_at, size, dropped}` |
| `GET /api/_unsaved/<model>/<id>` | `{entry, dropped}`: the person's own entry with `stale` when the record moved on |
| `DELETE /api/_unsaved/<model>/<id>` | Discard the person's own entry |

They need a signed-in browser session and its CSRF token, and that the person can read and
update the record now. Fields the person may not write are left out and named in `dropped`;
unknown fields are refused. Keeping edits never runs validators, events, numbering or history.
A save removes the saver's entry, and deleting a record removes everyone's, in the same
transaction. The format of `changes` is in
[Unsaved changes: keep edits on leave, never write the record](../internal/unsaved-changes.md).

