# Migrations

Startup creates a fresh database or verifies an existing schema. It does not
silently alter existing tables. A model change raises `SchemaError` until its
explicit migration has been applied.

In an app, `evlet makemigration <app> --instance <name>` writes the next step to
`apps/<app>/migrations/` and `evlet migrate <name>` applies it ([the app layout](app-layout.md#changing-an-installed-app)).
Each file holds one `migration = Migration(...)` with the operations below. An application
assembled in Python declares its history on `Database` itself:

```python
from evlet import AddField, AddIndex, Boolean, Database, Migration, RenameField

migrations = [Migration(
    "0001_contact_details",
    RenameField("customer", "name", "display_name"),
    AddField("customer", "active", Boolean(required=True), backfill=True),
    AddIndex("customer", "display_name"),
)]

database = Database("app.sqlite3", registry, migrations=migrations)
database.initialize()  # Fresh setup or verification; never upgrades existing tables.
```

Declare the complete shipped history on `Database` so fresh startup records its
baseline along with the latest schema. Pass this database to `Application` as in
the Playground. When the schema changes, run `database.migrate(migrations)`
explicitly before startup, using the complete history including the new steps.

The current model definitions must describe the target schema, including
`display_name = Text(...)`, `active = Boolean(required=True)`, and
`index=True` on `display_name`. `CreateModel(HistoricalModel)` adds a model;
`AddIndex(..., unique=True)` adds a uniqueness constraint, and `AddIndex(table, ("a", "b"),
unique=True)` adds a [`Meta.indexes`](models.md#composite-and-unique-indexes) entry. `DropIndex` takes the
same arguments and undoes it: `DropIndex("customer", "display_name")` clears `index=True`,
`unique=True` clears `unique=True`, and a tuple removes the `Meta.indexes` entry with that
uniqueness. A changed index, such as one that becomes unique or covers other fields, is a
`DropIndex` of the old one and an `AddIndex` of the new one, in that order. `DropField` takes every
`Meta.indexes` entry that names the dropped field out with it. A `DropIndex` of an index the instance
never had is done without a change, when one of the migrations it already ran made that index (an
`AddIndex`, or a `CreateModel` or `AddTable` whose model declared it): an instance created from models that
no longer declared the index records that history without the index. A `DropIndex` of an index that no
applied migration made is still refused. A `RenameField` renames the field in the `Meta.indexes` entries
that cover it, as the database renames the column inside the index, and a later `DropIndex` may name
the fields by their old or their new names: it drops the database index on the columns they have now.
When a later `AddField` reused an old name, a `DropIndex` by the names the index had when it was made
still drops it, unless an index now covers the new field under those names.
Keep historical field
and model definitions in migration files unchanged. Do not point an old
`CreateModel` operation at a model definition that will keep changing.
Migrations compare stored fields only, so a frozen class may have any Python name:
`CreateModel` uses its `storage_name` (or lowercased class name) and its fields.

## Adopting a table made before migrations

An app that ran without a migration list for a while has tables that no migration created. When
it adopts migrations in the same release as a model change, its first migration usually creates
those models, and a plain `CreateModel` then fails because the table already exists. Mark those
steps `if_missing=True`:

```python
from evlet import AddField, Boolean, CreateModel, Migration, Model, Text

class Contact(Model):            # frozen copy of Contact as the database has it
    name = Text(required=True)

migrations = [
    Migration("0001_contact", CreateModel(Contact, if_missing=True)),
    Migration("0002_active", AddField("contact", "active", Boolean(default=True))),
]
```

On a database where the table exists, the step checks it against the frozen class (the saved
schema, then the table's columns, foreign keys and indexes) and keeps it with its rows. Any
difference fails the whole batch with a message naming it, for example
`CreateModel(Contact, if_missing=True): the existing contact differs from this definition`, and
nothing is written. On a new database the step creates the table as `CreateModel` does. The
option is part of the step's checksum only when it is set, so existing histories keep theirs.
A plain `CreateModel` of a table that exists still fails, and its message points at this option.

## Adding a child table

`AddTable(parent, name, ChildClass)` adds an owned table to an existing model. `parent`
is the owning model's storage name, `name` the `Table` attribute and `ChildClass` a frozen
copy of the row model. The engine adds the hidden owner Link and row position itself, the
same way the registry does for `Table(ChildClass)`, so the migration never declares
`evlet_owner` or `evlet_position`.

```python
from evlet import AddTable, Child, Integer, Migration, Text

class Dependent(Child):          # frozen copy of Employee.Dependent
    full_name = Text(required=True, max_length=120)
    age = Integer()

migration = Migration("0002_dependents", AddTable("employee", "dependents", Dependent))
```

Pass `storage_name=` or `owner_field=` when the live `Table(...)` sets them. A nested
table (a table inside the new row model) is its own `AddTable` whose parent is the new
table's storage name, such as `AddTable("employee_dependents", "documents", Document)`.

## Planning a migration

`database.plan(migrations)` reports what `migrate(migrations)` would do without writing
anything. It opens the SQLite file read-only.

```python
plan = database.plan(migrations)
print(plan.text())
```

`MigrationPlan.pending` lists the migrations not yet applied. `differences` lists each
`(model, field, text)` that still separates the schema those migrations produce from the
current models, for example `employee.days: type is 'integer' after the migrations and
'decimal' in the models`. `suggestion` is Python for one migration covering what can be
inferred: new models (`CreateModel` with a frozen class), new child tables (`AddTable`),
new fields (`AddField` with a frozen copy of the field), a single renamed field
(`RenameField`), removed fields (`RetireField`), removed models (`DeleteModel`, with a warning), safe type
changes (`AlterField`), removed
indexes (`DropIndex`, written first) and new indexes (`AddIndex`). A required field without a fixed default gets `backfill=...`, and changes
it cannot write become `#` comments; fill both in by hand. A removed field's values are not
moved anywhere: add a `RunData` step when they belong in new fields.
`migrate()` refuses a mismatch with the same list of differences, so the error names the
model, field and property that differs.

`RenameField` also renames the field in the Controls settings stored for its model: the field's own
override, a list view's columns, sort and tabs, a layout's fields and side panel, a role's readable
and writable fields, and the filters of workspace shortcuts to the model. Text that names the field
inside a condition or template (a naming series, an approval rule override, a custom field's rule,
a print design) is not rewritten; Controls lists such an override under Needs attention until it is
saved again.

Migrations run under one SQLite write transaction. The complete pending batch,
its history entries, and the schema snapshot commit together after structure,
record validation, and foreign-key checks pass. Failures roll everything back.
Applied names and operation checksums prevent silent edits, omissions, or
reordering. Repeated runs skip applied steps. Concurrent runs serialize.

Fresh initialization with declared migrations creates the latest schema and
records that history atomically. Later upgrades skip those steps and apply only
new migrations, just as on a database upgraded from an older version. Startup
checks declared history for changed, removed, reordered, or unapplied entries.

For a database initialized without a migration list, initialize it
with its existing models and their complete history before changing those models.
This validates its columns, constraints, and data before adopting the baseline;
it does not replay operations or backfills. `database.migrate(migrations)` can
also create or adopt the current baseline explicitly. Without a declared list,
`initialize()` cannot infer migration names or checksums from model definitions.
A legacy database without schema metadata must first be initialized with its
original models, then explicitly upgraded.

Supported operations are deliberately bounded: add a model (or adopt its existing table), add a child
table, add a field, rename a field, add an index, retire or drop a field, delete a model, convert a field safely, make
a field required or optional, run a data step, and recalculate stored values. Fixed backfills are validated; required added fields need a value. Callable or
NUL-containing backfills, non-null Link backfills, other type changes, narrowing
changes, and reverse migrations are not supported. They fail instead of rebuilding tables or guessing
how to transform existing data. Changes to runtime defaults alone do not require a database migration.

## Retiring and dropping fields

`RetireField(model, name)` takes a field out of the models: remove it from `models.py` and the
field leaves schema checks, the HTTP API and every screen. Its column and stored values stay, and
the column becomes nullable so new records leave it empty. Data in the Activity is not touched. Use it whenever a field stops being used; nothing is lost.

`DropField(model, name)` later deletes the column and its values. It needs a field an earlier
migration retired (not one retired in the same migration, so the values can be checked or moved
first; a later migration in the same run is fine, since data steps run with their own migration), and it destroys data, so `migrate()` refuses it unless called with
`allow_destructive=True`. From the CLI, `evlet migrate <instance> --allow-destructive` runs it
after writing the usual backup to `data/backups/`.

A retired Link loses its foreign key, so the records it pointed at can be deleted later; its
stored ids stay as they were.

## Deleting a model

`DeleteModel(model)` deletes a whole model in one step: remove its class (and its registration) from
the app, then add the operation with the model's storage name:

```python
from evlet import DeleteModel, Migration

migration = Migration("0007_remove_transit_arrival", DeleteModel("transitarrival"))
```

It deletes, in one migration transaction:

- the model's table, the tables of its `Table` rows (nested ones too), and their indexes;
- every framework row keyed by the model's name, in all four SQLite files: attachments, Activity
  entries and comments, mentions, release snapshots, sequence counters, custom fields, Controls
  overrides (field, list, layout, naming, permission, state and rule) and workspace shortcuts to it,
  unsaved drafts, saved import mappings and remembered values, linked users, queued jobs and
  schedules, record events, mail links, retired fields and prompt tickets. Eva chats opened from one
  of its records and the tool call log keep their rows and lose the record they named.

Attachment files on disk are deleted only after the database change is saved: `evlet migrate` deletes
them once the migrated database is in place, and `database.migrate(migrations, storage=storage)` once its
transaction commits (without `storage`, `Applied.files` lists them). A file that is already missing is
fine. The Controls audit log keeps its entries and gains one recording the deletion.

It destroys data, so like `DropField` it needs `allow_destructive=True` (`evlet migrate <instance>
--allow-destructive`, which writes the usual backup first). It is refused, with a message naming the
cause, while:

- the app still defines the model or one of its row models;
- another model, another model's `Table` rows or a field not yet retired links to it (retire the
  field with `RetireField` first; a retired link keeps its column, not its foreign key);
- a Reference (`AnyLink`) field of another model still holds one of its records (clear those values
  with a `RunData` step in an earlier migration);
- the model is an append-only ledger (turn that off with `SetAppendOnly` in an earlier migration).

`evlet makemigration` writes `DeleteModel` when a model disappears from an app, with a `# WARNING`
note saying what it deletes, and prints the same warning. A row model removed together with its
document goes with the document's `DeleteModel`. Framework tables that hold model names register
themselves in `evlet/model_keyed.py`; `tests/guards/test_model_keyed.py` fails when one is missing.

On SQLite, retiring a field and dropping a Link field edit the table's stored definition with
SQLite's documented in-place procedure for constraint changes (`writable_schema` with a schema
version bump), inside the migration transaction. Stored rows are not rewritten. A SQLite build in
defensive mode refuses this, and the migration then fails with a message saying so.

## Changing a field's type

`AlterField(model, name, new_field)` accepts only conversions every stored value survives:

| From | To |
|---|---|
| `Integer` | `Decimal`, `Currency` or `Percent` (values are multiplied by 10^scale) |
| `Decimal` (any decimal kind) | a decimal kind with the same or a wider scale |
| `Text` | `Text` or `LongText` with the same or a longer `max_length` |
| `Select` | `Select` with the same choices plus new ones |

`minimum`, `maximum` and `required` may change too (below). `unique`, `index` and Link targets may not.
Each stored row is converted and validated against the new definition inside the migration
transaction; a value that overflows or fails (a bound, a length) names the record and rolls the
batch back. Activity entries keep the values they recorded.

```python
from evlet import AlterField, Decimal, Migration

Migration("0003_half_days", AlterField("leaveapplication", "days", Decimal(scale=1)))
```

## Making a field required or optional

`AlterField` changes `required` on a table that has rows:

```python
from evlet import AlterField, Migration, Text

Migration("0004_phone_required", AlterField("contact", "phone", Text(required=True), fill="unknown"))
Migration("0005_note_optional", AlterField("contact", "note", Text()))
```

* **Optional.** Making a field optional always works. Stored values stay as they are.
* **Required.** Every row needs a value. `fill=` is a fixed value, checked against the new field
  like a backfill, that is stored in the rows that have none. Without it, or if rows are still
  empty, the batch fails and nothing is written:
  `contact.phone cannot become required: 3 records have no value, the first #01jk.... Give
  AlterField a fill= value, or fill them with a RunData step in an earlier migration`. A Link
  takes no fill (fill those rows with a `RunData` step). `fill=` goes only with `required=True`.
  A `RunData` step runs after its own migration's operations, so a step that fills the values
  belongs in an earlier migration.
* On SQLite the column's `NOT NULL` is added or removed in place, with the same documented
  procedure as `RetireField`, after the rows are checked inside the migration transaction.
* `evlet migrate --plan` suggests the `AlterField` and notes when `fill=` may be needed. `fill`
  is part of the step's checksum only when it is given.

## Data steps

`RunData(function)` runs trusted Python that moves or fills values, for example when one field is
split into two:

```python
from evlet import AddField, Migration, RetireField, RunData, Text

def split_names(session):
    Employee = session.registry.models["employee"]
    for record_id, full_name in session.connection.execute('SELECT "id", "full_name" FROM "employee"').fetchall():
        first, _, last = full_name.partition(" ")
        session.update(Employee, record_id, first_name=first, last_name=last)

migration = Migration(
    "0004_split_name",
    AddField("employee", "first_name", Text(default="")),
    AddField("employee", "last_name", Text(default="")),
    RetireField("employee", "full_name"),
    RunData(split_names),
)
```

Each data step runs right after its own migration's structural operations, in declaration
order, so a later migration in the same run (a `DropField`, say) cannot remove what it reads.
`Recompute` still runs once, after every pending migration. `session` is a trusted Session over
the current models, so a step that runs before a later migration adds a field should not read or
write that model through the session; use `session.connection` with parameterized SQL instead.
Read retired columns the same way.

By default the session refuses writes to confirmed, tracked, posted and finite-v1 documents, as any
trusted session does. A step that must change them is declared `RunData(function, maintenance=True)`
and runs only when the admin allows it for that run: `evlet migrate <instance> --allow-maintenance`,
or `migrate(migrations, allow_maintenance=True)` from Python. Each such step writes a Controls
audit row (actor `cli`, area `Records`, the migration's name) and logs a warning. Their Activity entries
stay as they were; the step writes no Activity entries of its own.

The migration checksum covers the function's source, `maintenance` and `seed`, so keep the function in
the migration file and never change it once applied. Any exception rolls back the whole run,
structural changes included. Like `Recompute`, data steps do not run on a new database or when a
database adopts its baseline: they were written for older model shapes. Seed steps are the exception.

### Seed data

`RunData(function, seed=True)` creates starting records a new instance needs, such as units or tax
profiles:

```python
def starting_units(session):
    Unit = session.registry.models["unit"]
    for code in ("PCS", "KG"):
        if not session.list(Unit, filters=[["code", "eq", code]]):
            session.create(Unit, code=code)

Migration("0007_units", RunData(starting_units, seed=True))
```

On an existing database a seed step runs in sequence like any data step. On a new database
(`migrate()` or startup creating the tables from the current models) and on a baseline database
(initialized from the current models, then given its migration list), Evlet runs every seed step of
the history, in migration order, once the tables exist, and no other data step. A seed step
therefore runs against today's models on a new instance: keep it working with the current models
and make it idempotent (create a record only when it is missing). A seed step cannot be a
maintenance step. See [Seed data on new instances](../guides/upgrade-an-app.md#seed-data-on-new-instances).

## Recalculating stored values

```python
from evlet import Migration, Recompute

Migration("0004_vat_rounding",
          Recompute("invoice_items", ("net", "vat")),
          Recompute("invoice", ("net_total", "grand_total")))
```

`Recompute(model, fields)` recalculates stored calculated fields of every existing row with
the current formulas. The model is a storage name, including an owned table such as
`invoice_items`; each whole document is loaded and settled, so totals see the new row
values, Link paths are read in the same transaction and results round with each field's
`rounding`. `today()` is the UTC date. Recompute runs inside the migration transaction after
the batch's structural changes, in declaration order. A result that is pending, an error or
outside the field's bounds fails the migration and rolls back the whole batch. It is part of
the migration checksum like any operation. When the batch recalculates every stored result
of a finite-v1 document, its saved documents are marked as calculated with the active
formulas, so they save without a recalculation request. On the recalculated rows, values of
fields whose `applies_when` is false are stored as null, matching the results. String formulas are supported on
models without tables or query sources. Like other operations, Recompute is not replayed
when a database adopts its baseline (a fresh database, or one initialized without history).

Recompute skips records in their released set (a `release=True` step): they keep their saved
results and their recorded formula version, so what their `@release` posted still matches. Every
other record is recalculated and moves to the active formula version. `database.migrate()` returns the applied migration names as a list whose
`skipped` attribute counts the records kept, and the `evlet.migrations` logger reports the
count. Each record Recompute changes gets a `recomputed` [Activity](../guides/activity.md) entry when its
model keeps an Activity.

Released records are recalculated only when an admin asks for it, for one migration run:
`evlet migrate <instance> --recompute-posted`, or `database.migrate(migrations,
recompute_posted=True)` from Python. The default stays off. Every Recompute operation of that
run then includes released records; each one that changes gets a `recomputed` entry with
`"posted": true`, the run writes one Controls audit row (actor `cli`, area `Records`) and logs
a warning with the count, and `posted` on the returned list counts them. What their `@release`
posted is not rewritten; reopen and release a record again to post its new totals. Browser requests never run migrations, so Controls has no such switch.

Back up existing databases before migrating. A backup is not a rollback command:
restoring it after later writes would discard those newer writes.

