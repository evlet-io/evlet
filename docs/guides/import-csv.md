# Import CSV and remembered values

People can import CSV files into a model, and forms can remember values from one new record to
the next.

## CSV import

`Meta.importable = True` lets people create a model's records from a CSV file (0.4.22). It is opt-in: a model
without it has no import route and no Import button.

```python
class Customer(Model):
    class Meta:
        importable = True
```

A model's list then shows **Import** to a role that may create it. The person picks a file, maps its columns to
fields (the columns that match a field's label or name, and the mapping they saved last, are filled in), **Check**s
it and then **Import**s it. A Table's columns map as `children.<table>.<field>`; with a **key column**, rows that
share a key are one record and each row adds its Table rows, and a row with a blank key continues the record above
it.

| Route | Does |
| --- | --- |
| `GET /api/<model>/import` | `{model, label, columns, saved, limits}`: what a column can fill for this person (`path`, `label`, `type`, `required`, `table`, `target`, `options`) and their saved mapping |
| `POST /api/<model>/import/check` | A dry run: `{csv, mapping, key, save_mapping}`. Every record is created and checked in a transaction that rolls back |
| `POST /api/<model>/import` | The same body, plus `all_or_nothing` (default true): create every record in one transaction |

Both POST routes answer `{dry_run, records, rows, valid, created, ids, errors, error_csv}`: 201 when records were
created, else 200 with the errors (`[{line, column, message}]`, line 1 being the header) and `error_csv`, the
failing records' rows with an `Error` column, ready to fix and import again. A body the route cannot read (no
header, an unknown column or field, a field mapped twice) is a 422.

- **The same create as a form.** Each record goes through `POST /api/<model>`'s pipeline as the person: create
  permission, field write rules (a field they cannot write is not offered and is refused in a mapping), naming,
  Controls rules, `@validate`, `derive()`, required Tables and unique values. A dry run runs all of it and writes
  nothing: sequence numbers, Activity, jobs and events roll back with the transaction.
- **All or nothing.** By default one failing record means nothing is created. `all_or_nothing: false` creates the
  records that pass, each in its own savepoint.
- **Cells.** A blank cell leaves the field to its default. Whole numbers may have thousands separators; Booleans are
  yes/no, true/false or 1/0; dates are `2026-03-31` or `31-03-2026`. A Link cell is a record id, or the name or
  title of exactly one record the person can read; none or several is an error on that row.
- **Saved mappings.** `save_mapping: true` keeps the mapping and key for this person and model in
  `evlet_user_prefs` (scope `import`), even on a dry run.
- **Limits.** 2,000,000 characters (the JSON body may be 4 MiB on these routes, and `evlet proxy` sets nginx to
  match), 5,000 rows, 1,000 records, 200 columns. Models with `Meta.api` other than `"full"`, ledger models and
  Table row models cannot be importable.

The Playground's Customer and Expense lists import CSV files.

## Remembered values

`remember=True` on a field makes a new record's form suggest the value this person last saved in it, for that
model: the supplier they always buy from, the currency they always pay in. It works on Link, Select and the plain
field types (text, numbers, dates, Booleans, tags).

```python
class Payment(Model):
    currency = Select(CURRENCIES, required=True, default="AED", remember=True)
    supplier = Link(Supplier, remember=True)
    terms = Integer(initial=F("supplier.terms"), remember=True)
```

- Every create and update a person saves over HTTP keeps the saved value in `evlet_user_prefs` (scope `remember`,
  key `<model>.<field>`), in the save's transaction. An empty value forgets it. Saves through an API key, and
  writes from Python, keep nothing.
- `GET /api/<model>/remembered` answers `{"values": {field: value}}`: the person's kept values of the fields they
  may still write, still valid for the field, and for a Link only a record they can still read. A role that cannot
  create gets `{}`. The schema marks such fields `"remember": true`.
- The browser fills a new record with them before it shows the form, like values in the address. The address, an
  outcome's values and a Duplicate's copy win over them; a field's `default=` and `initial=` apply when the person
  has no remembered value. A remembered value is a suggestion: the server checks it on save like any other.
- `remember=True` is refused on calculated, fetched, virtual and read-only fields, Sequences, States, Images and
  AnyLinks.

## In the browser

A new record's form starts with the person's last saved value of each `remember=True` field
(`GET /api/<model>/remembered`), below the address's values, an outcome's values and a Duplicate's copy
([Remembered values](#remembered-values)). A list whose model has `Meta.importable = True` shows
**Import** beside New to a role that may create: choose a CSV, map its columns (saved mappings and matching names
come filled in), pick a key column for files with Table rows, **Check** it and **Import** it. The check lists the
first errors by line and offers the failing rows as a CSV with an Error column; nothing is created until every
record passes ([CSV import](#csv-import)). A report column with `report=` links each cell to
that report with filters from the row ([Drill down](reports.md#drill-down)).

