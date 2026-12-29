# Models and records

What every model and record has: abstract bases, indexes, ids, names, titles and record times.

## Abstract models

A base that several documents share declares `Meta.abstract = True`. It holds fields, Tables,
`derive()` and hooks like any model, and it may live in `models/`, but it is not a model of its own: discovery
skips it, so it has no table, no schema entry and no migration. Each concrete model built from it gets its own
table with the base's fields and rows.

```python
class TradeDocument(Model):
    class Meta:
        abstract = True

    class Line(Child):
        qty = Decimal(scale=2, default=1)
        rate = Decimal(scale=2, default=0)
        amount = Decimal(scale=2, derived=True)

    party = Link(Party)
    lines = Table(Line)
    total = Decimal(scale=2, derived=True)

    def derive(self):
        for line in self.lines:
            line.amount = (line.qty or 0) * (line.rate or 0)
        self.total = sum(line.amount for line in self.lines)

class SalesOrder(TradeDocument):
    pass

class PurchaseOrder(TradeDocument):
    pass
```

* `abstract` is read from the class's own `Meta` only and never inherited: a subclass that does not
  repeat it is concrete, even when it inherits the base's `Meta` or subclasses it.
* An abstract class is refused, with a message naming it, by `Registry(...)`, as a `Link` target and by
  `context.create`, `context.get` and the other calls that resolve a model.
* The checks that run when a class is created still run on it, so a mistake in the base fails where it is
  declared.

Shared row bases may live in `models/` too. Discovery skips every `Child` class, abstract or not: a row
model is reached through a document's `Table(...)`, which gives each Table its own row table, so a
module-level `Child` is never a top-level model. One concrete `Child` may serve several documents'
Tables, and a `Child` base may hold the fields its rows share:

```python
# models/lines.py
class LineBase(Child):
    qty = Decimal(scale=2, default=1)
    rate = Decimal(scale=2, default=0)

class PurchaseLine(LineBase):
    item = Link(Item)

# models/documents.py
class PurchaseOrder(Model):
    lines = Table(PurchaseLine)

class PurchaseReturn(Model):
    lines = Table(PurchaseLine)
```

`Meta.abstract = True` on a `Child` base is not needed for discovery, and is harmless.
It stays useful on the document side: a shared base that holds fields, Tables and `derive()` for several
documents (the `TradeDocument` above) still needs it, since that base is a `Model`, not a row. On a
`Child` base it only marks the intent for readers; a `Table(...)` may still name the base itself.

## Composite and unique indexes

`Meta.indexes` declares indexes over one or more fields, the same way on normal and ledger models.
An entry is a tuple of field names, or the tuple with `{"unique": True}`:

```python
class Sample(Model):
    station = Link(Station, required=True)
    on_date = Date(required=True)
    kind = Select(("spot", "average"), default="spot")

    class Meta:
        indexes = [(("station", "on_date", "kind"), {"unique": True}), ("on_date",)]

class Part(Child):
    code = Text(max_length=20, required=True)

    class Meta:
        indexes = [(("evlet_owner", "code"), {"unique": True})]  # a code once per record
```

- The database enforces a unique entry. A create or update that breaks
  one raises `ValidationError` with the same message on each of the entry's fields, such as
  `Another record already has the same station, on date and kind`. HTTP answers 422 with those
  field errors, as for any validation error. Rows that leave any of the fields empty (null) never
  clash.
- An entry names stored fields with one column each, and may name the row `id`. An `AnyLink`
  (two columns) and `RichText` are refused, with a message naming the field.
- A `Child` row names its owner field, `evlet_owner` unless `Table(..., owner_field=...)` says
  otherwise, to make a value unique per record. Its error says `Another row of this record
  already has the same code` and is reported on the row's own fields.
- A single field can still take `index=True` or `unique=True`. A plain `unique=True` field keeps
  its `ConflictError` (409 over HTTP).
- The saved schema records the entries, and the startup check compares them with the database:
  a missing index is a `SchemaError`. A model without `Meta.indexes` saves the same definition as
  before. `AddIndex("sample", ("station", "on_date", "kind"), unique=True)` adds an entry to an
  existing table, and `evlet migrate --plan` suggests it.

## Updates, deletes, and relationships

```python
invoice = database.update(Invoice, invoice.id, total="125.50")
customer = database.related(invoice, "customer")

with database.transaction() as tx:
    tx.update(Customer, customer.id, name="New name")
    tx.delete(Payment, payment.id)
```

`update` returns a new snapshot. `delete` removes one existing record or raises
`NotFoundError`. Foreign keys restrict deletion of referenced records; there is
no implicit cascade. Uniqueness and foreign-key failures raise `ConflictError`.
An exception leaving a transaction rolls back its writes together. Transactions
use `BEGIN IMMEDIATE` so validation/read/modify work is serialized with other
writers; keep transaction bodies short.

`related(record, field_name)` resolves a `Link` through the registered model API,
returning `None` for a null link. It works on both `Database` and transaction
sessions. Reverse traversal uses ordinary filters on the referencing model.

## Record ids

Every record has an `id` that never changes. Links, child rows, the activity and
URLs all point to it.

- **In storage** it is a 63-bit integer: 42 bits of milliseconds since 01-01-2026 UTC, then
  21 random bits, so ids sort in creation order. SQLite keeps it as the `INTEGER PRIMARY KEY`
  (the rowid). The framework makes every id in one helper and
  draws again if one is ever taken.
- **Everywhere else** it is 13 lowercase Crockford base32 characters, such as
  `01hc1sd9vc1ye`: JSON bodies, Link values, `{"model", "id"}` AnyLink values, URLs
  (`/api/invoice/01hc1sd9vc1ye`, `/app/invoice/01hc1sd9vc1ye`), the neutral schema, Eva and
  MCP tools. Ids are never JSON numbers, because a browser cannot hold 63 bits in a number.
  Input accepts any case and reads `I` and `L` as `1` and `O` as `0`.
- **In Python** `record.id` and Link values are `evlet.identity.RecordId`, an `int` whose
  `str()` is the text form. `database.get(Invoice, "01hc1sd9vc1ye")` and
  `database.get(Invoice, record.id)` both work. `to_dict()` gives text ids.
- **Older rows** keep their small ids: 42 reads and writes as `000000000001a`. Nothing is
  rewritten when an instance upgrades.

### Only Evlet makes ids

Evlet draws the id of every new record itself, on every create path: HTTP, `context.create`,
`tx.create`, `database.create`, table rows, copies, data migrations,
seeds and fixtures, Eva, tools, MCP and the Connector (which all write through the HTTP routes),
and `self.context.session` in handlers. An `id` given by the caller is **refused**, never silently
dropped, with `ValidationError({'id': 'The id is assigned by Evlet when the record is created and
never changes; leave it out'})`, HTTP 422 over the API. Ignoring it would hide a bug: the caller
would go on using an id that no row has. The same error refuses an id change on every update path:
PATCH, `context.update`, `tx.update` (inside `tx.maintenance()` too), `context.move` values, and
`self.id = ...` in an action or hook.

Table rows name their saved rows by `id` to update, keep or reorder them, as before. A row id that is
not one of the parent's saved rows is refused, and a new row never takes the id it is given.

The database refuses an id change too. Every model table has a trigger (`evlet_<table>_fixed_id`)
that aborts an `UPDATE` changing `id`, so raw SQL cannot
break the links that point at a row; Evlet raises `ConflictError('<table>: record ids never change')`.
New tables get it when they are created, every migration batch adds it again (a rebuilt table loses its
triggers), and framework step `0006_fixed_ids` adds it to existing instances on `evlet migrate`.
`id` stays the `NOT NULL` primary key. `evlet ids check INSTANCE` reports rows whose id is empty, zero
or negative (only raw SQL can write one) and tables missing the trigger. Nothing rewrites ids,
because links depend on them. [Ledger models](../guides/ledger.md#ids) keep database-assigned ids.

Writes also take a JSON integer for a Link or a row id, so older clients keep working;
responses only ever send text ids. Framework rows that are not records (accounts, activity
entries, jobs, attachments) keep their own number ids.

## Name and title

Every record model also has two standard columns, next to `id`. Table rows have neither.

- **`name`** is the human identifier, such as `INV-2026-00001`: optional and unique per model.
  `Meta.naming` decides how it is filled ([Naming series](../guides/sequences.md#naming-series)): a naming
  series, the model's `autoname(self, context)` method, or people typing it
  (`Naming(manual=True)`). Without naming it stays empty and read only. A series or autoname
  assigns it on create, on confirm, or when the record enters a state (`assign_on`); until then
  forms show "Assigned on save" or "Assigned on confirm". Once a record has a name, anyone who may
  write the `name` field can change it through the normal edit; a taken name is refused. Links
  point to the id, so changing a name updates one row and breaks no link or bookmark.
  `Naming(..., label="Project number")` labels the field for the model's domain; it is "Name"
  otherwise.
- **`title`** is the display text that Link pickers, lists, search, breadcrumbs and Eva show. Declare
  a `title` Text field and that field is the title. Otherwise the framework fills it on every
  write from `Meta.title_field = "customer_name"` or a template
  `Meta.title = "{first_name} {last_name}"`, and falls back to the name, then the text id. It is not
  unique. A role reads it only when it may read its source fields.

```python
class Customer(Model):
    customer_name = Text(required=True)

    class Meta:
        title_field = 'customer_name'
        naming = Naming(Series('CUST-{#####}'))
```

`name` is reserved: an `Application` refuses a model that declares its own `name` field. Rename
it with `RenameField('customer', 'name', 'customer_name')` in an app migration. Frozen classes in
older migrations may keep their `name` field, because they describe the schema of that time.

`docstate` is reserved for the State field: a State under any other name, and a `docstate` that is
not a State, fail when the class is defined. Rename an older State with
`RenameField('invoice', 'status', 'docstate')` in an app migration.

Tables made before these columns existed get them at the end of the next app migration batch, or
from framework migration `0003_record_names`, which `evlet migrate` runs
([Upgrade Evlet](../guides/upgrade-evlet.md)). Every title is filled; existing rows keep an
empty name unless the app fills them. A data migration that moves an older number into `name` calls
`session.add_standard_columns(Model)` first, as the Playground's `0008_record_names` does for
invoice numbers. A model that declares its own `name` (a frozen class in older migrations) has
neither standard column, as its table had neither then.

## Record times

Every model table, Table rows included, has four more framework columns: when the record was created
and last changed, and by whom.

| Column | Holds |
|---|---|
| `evlet_created_at` | UTC time of the create, such as `2026-11-04T08:15:30.125Z` |
| `evlet_created_by` | the user id, or empty for the engine |
| `evlet_modified_at` | UTC time of the last write that changed the record |
| `evlet_modified_by` | the user id of that write, or empty for the engine |

They are not fields. They never appear in a model's fields, forms, lists, filters, imports or the
schema, and no request or `Session.create` can write them (an unknown field is refused). A model may
not declare a field with one of these names.

**Filled on every write**, in the same statement as the write and so in the same transaction:

- the record routes and the document pipeline (create, update, actions and moves),
  under the person who sent them, an API key's user included;
- the rows a `@release` hook posts through `self.context.session`, under the person whose move posted them;
- trusted Python: `business.context(user)` writes under that user. A raw `Session` writes as the
  engine unless code sets `session.actor` to a user id first;
- imports and data migrations, which write through `Session`.

A record route or document write that changes nothing leaves the times alone. A change to a Table row counts as a
change of its document. A note, message, file or other Activity entry does not change the record, so
it does not move "Last modified". `sequences.backfill()` is a repair and
leaves the times alone.

**Why columns and not the Activity.** The [Activity](../guides/activity.md) records who and when, but only for
models that activity (a State or `Meta.activity`), and raw `Session` writes, data migrations
and `sequences.backfill()` write no entries. Columns are right for every write path and cost nothing
to read: they come with the row the detail already loads.

**Details** carry them as `_audit`, outside the record's ETag, so a person renaming themselves does not
make open records stale:

```json
"_audit": {"created_at": "2026-11-04T06:02:00.000Z", "created_by": {"id": 1, "name": "Aslam"},
           "modified_at": "2026-11-04T08:01:12.410Z", "modified_by": {"id": 2, "name": "Priya S."}}
```

`name` is the person's short name, then full name, then username, as Settings shows it. `created_by`
and `modified_by` are `null` for engine writes, and always `null` for portal roles, who may see when a
record changed but not which staff member changed it. Every desk reader of the record sees them, as
the Activity already shows actors to readers. Lists do not carry `_audit`. Discovery's read schema describes
`_audit`, so MCP clients and the connector can check record output against it.

**Existing databases.** Framework migration `0004_record_times` (`evlet migrate`) adds the columns and
fills them: from the record's Activity where it has one (the first entry that changed the record, and
the last), otherwise from the time in the record's [id](#record-ids), with no one as who. Rows whose
id holds no time (small ids from before time-ordered ids) stay empty, and screens show nothing for
them. The next app migration batch adds them too, before its first step, so data migrations can write.

## Ids, names and titles on screen

Record addresses use the record's text id, `/app/invoice/01hc1sd9vc1ye`, so changing a name never
breaks a link or a bookmark. An older bookmark with a decimal id opens the same record and the
address changes to its text id. A record page shows the record's `title` as its heading and, when
the model has naming, its `name` next to it in a monospaced font, or "Assigned on save" or
"Assigned on confirm" until it has one. Link pickers, list rows, search and the recent records
show titles; the schema's `title_field` is `title` for every record model
([Name and title](#name-and-title)).

## Created and last modified on screen

The footer of every record page shows when the record was created and last changed, and
by whom: `Created Aslam · 2 hours ago`. Hover or focus a time for the exact time in your zone
(`04-11-2026 12:05 GST`); click it to show every time there exactly, which is remembered for you. The
times move on by themselves while the page is open. Who links to Controls Users for people who may
open Controls. Portal users see the times only. See
[Record times](#record-times) for what is recorded and
[Relative times](ui-components.md#relative-times) for the `RelativeTime` component.

