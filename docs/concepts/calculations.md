# Calculations

A document's formulas are declared once in Python. Evlet compiles them into a typed,
versioned plan. The browser runs the plan as a preview. The server runs the same plan
as the authority before it saves. This page is the public contract; the
[formula language](../reference/formulas.md) lists the operators and helpers, and
[field rules](../guides/field-rules.md) and [owned tables](../guides/owned-tables.md) show the rest.

## Declaring a document

```python
from evlet import Model, Child, Table, Decimal, Currency, Boolean, Rule
from evlet.calc import D, F, parent, row, round, coalesce, safe_divide, when, days, today

class InvoiceItem(Child):
    qty = Decimal(default=1, minimum="0")
    rate = Currency(default=0, minimum="0")
    vat_rate = Decimal(scale=4, default=5)
    taxable = Boolean(default=True)
    effective_rate = Decimal(scale=4, stored=False, compute=taxable * vat_rate)
    entered_amount = Currency(compute=round(qty * rate, 2))
    net_raw = Decimal(scale=None, stored=False,
                      compute=entered_amount / (1 + parent.inclusive * effective_rate / 100))
    net = Currency(compute=round(net_raw, 2))
    vat = Currency(compute=parent.inclusive * (entered_amount - net)
                   + (1 - parent.inclusive) * round(net * effective_rate / 100, 2))
    total = Currency(compute=net + vat)

class Invoice(Model):
    class Meta:
        calculation_language = "finite-v1"
        numeric_profile = "finite40-hu18-v1"
    permissions = {"admin": Rule(("read", "create", "update", "delete"))}
    inclusive = Boolean(default=True)
    items = Table(InvoiceItem)
    net_total = Currency(compute=items.sum("net"))
    taxable_net = Currency(compute=items.where(taxable=True).sum("net"))
    grand_total = Currency(compute=items.sum("total"))
```

A `Child` is registered only through a `Table`. `Registry(InvoiceItem)` is refused with
`InvoiceItem is a Child row model. Declare row models inside their document with Table(...)`.
In an app's `models.py`, where discovery registers every model class it finds, nest the row
class in its document (`class Invoice(Model): class Item(Child): ...`).

A root selects finite-v1 with `Meta.calculation_language`, or by using expression
computes, `initial=` or a field rule (`applies_when`, `required_when`, `locked_when`)
anywhere in its tree. Such a model is written through `Context` and the HTTP routes, like any
finite-v1 document. Its owned tables inherit the plan. Legacy string formulas
(`compute="qty * rate"`) keep the legacy compiler and HALF_EVEN profile. One root cannot
mix the two. Finite-v1 roots do not support `Query` sources yet.

### Two formula languages

A field can be computed in two languages. Write new formulas with `F(...)` (this guide);
string formulas are the older language. They round differently, so the same arithmetic can
store a different last digit:

| | `F(...)` expressions (finite-v1) | String formulas (legacy) |
| --- | --- | --- |
| Written as | `compute=F("qty") * F("rate")`, `applies_when=`, `required_when=`, `locked_when=`, `visible_when=`, `initial=` | `compute="qty * rate"`, `visible_if=`, `required_if=`, `read_only_if=` |
| Division | 18 places, half up | 18 places, half even |
| Result stored in a field | The field's `rounding`: half up for `Currency` and `Integer`, half even for `Decimal` | Always half even, whatever `rounding` says |
| `round(x, n)` | Half up | Not available |
| Example: `Currency` result `1.005` (`qty` 1.005 times `rate` 1) | `1.01` | `1.00` |

Which one a model uses is decided per root document, not per field: one `F(...)` compute,
`initial=` or `*_when` rule anywhere in the root or its tables switches the whole tree to
finite-v1, and then every computed field in it rounds as in the first column. A root cannot
hold both kinds of formula; registration refuses the mix with `UNSUPPORTED_EXPRESSION`. Set
`Meta.calculation_language = "finite-v1"` to make the choice visible in the model. Switching an
existing model's formulas from strings to `F(...)` can change stored results at the last
place, so recompute and compare them in a test first (`Recompute` in a migration recalculates
stored values). This page does not change which language a model uses; it only says how each
rounds.

## Results and states

Each calculated value is `ready` (possibly null), `pending` or `error`:

* Null arithmetic, date arithmetic and ordered comparisons with null are pending
  (`COMPUTE_INPUT_MISSING`), never zero or null.
* `&` and `|` evaluate both sides; an error beats pending.
* A row a filter definitely excludes does not block the aggregate. A selected null
  value blocks it.
* Division by zero, range overflow, invalid dates and fractional day counts are errors.

A save requires every stored result to be ready. Any error blocks the save. A pending
virtual result that nothing stored depends on may stay pending.

## Graph and cycles

Each root compiles a template graph over every owned table. Value cycles fail at
registration, even for empty tables or currently false filters, with a closed path:

```text
MODEL_DEPENDENCY_CYCLE: lines[*].allocated -> unit -> allocated_total -> lines[*].allocated
```

Owned tables can nest up to 8 levels under finite-v1 roots. A table that contains its own
model type fails with `MODEL_CONTAINMENT_CYCLE`.

## Permissions and the browser plan

A calculated result is readable only when every input it reads is readable and every
collection it aggregates is complete for that user (no child row scope). A Link path also
needs every field on the path to be readable and no row scope on any looked-up model.
Otherwise the result is withheld. A withheld result still has to be valid for a save, so a user who can
write its sources learns whether a save failed: avoid bounds such as `minimum` on results
over inputs a writer cannot read. This also applies to values read through Link paths from
other records. A writer can learn from whether a save succeeds that an unreadable linked
value makes the result pending, out of bounds or out of range. Avoid bounds and non-null
requirements on results over linked fields a writer cannot read. `/api/schema` reports, per finite root, the plan hash and a
capability per calculated field the user can see (`local_universal` or `unavailable`). The plan is included only when every
calculated field is local for that user. A shipped plan lists only fields that user can
read (no hidden names, bounds or defaults); it carries its own hash and
`source_plan_hash`, the active plan's hash. Plan entries without `kind` are calculations;
entries with `kind` (`initial`, `applies_when`, `required_when`, `locked_when`) are a field's
suggestion and rules, named `field:kind` in the graph. The record view evaluates the shipped
plan in the browser and the server checks every write again.

A hidden unstored intermediate is a field declared `hidden=True, stored=False` with a finite
`compute=` on a model with `permissions` (where `hidden=True` makes a field unreadable), for example
a line's tax before the document rounds it once:

```python
class Line(Child):
    net = Currency(currency="code", compute=F("qty") * F("price"))
    tax_exact = Decimal(scale=None, stored=False, hidden=True, compute=F("net") * F("tax_code.rate") / 100)

class Bill(Model):
    tax_total = Currency(currency="code", compute=lines.sum("tax_exact"))
```

For a role that may read every input of its formula (and whose `read_fields`, if declared,
name it), the intermediate does not withhold the results that read it: `tax_total` is readable
and local. The shipped plan carries the intermediate's formula so the browser works out every
formula on the row, but the intermediate is never named in `capabilities`, never in the model's
schema fields, and never in a record, list or preview response. Its formula reaches the browser,
so do not use it to keep a rate or constant secret; for that, keep it out of the role's
`read_fields`, which withholds the plan as before. A write that names the intermediate (or a
result that reads it) is refused with its own error, such as `COMPUTED_FIELD_WRITE: this value
is calculated`, not the general "One or more values are invalid".

## Browser engine

`frontend/src/evlet/model/finite.ts` evaluates the same plan with no imports and no DOM. A
`FiniteDocument` session offers `set`, `addRow`, `removeRow`, `reorder`, nested `batch`,
`observe`, `snapshot` and `dispose`, plus the host inputs `setToday`, `setLookups` and
`lookupRequests`.
`ruleStates(handle)` returns `{field: {applies, required, locked, visible}}` for a row's fields
that declare rules, already resolved with the undecided rules above (`visible` is whether the
field shows: it applies and its `visible_when` is not false), and `tableStates(handle)` returns
`{table: {applies, visible}}` for the row's Tables that declare rules. `observeRules(handle,
listener)` calls the listener after each batch that changes one of them. A field the host sets
in a batch, or supplies with a new row, is touched for that batch: its suggestion does not
replace it. Values supplied when a session is created count as touched for new rows only.
Setting a field to the value it already has changes nothing. `ruleStates` reports a saved row's
lock as decided when the session was loaded (refined by lookups and `setToday` until the first
edit), like the server. After a save the record is loaded again and gets a new session, so the
saved state moves on. A batch publishes once; observers cannot mutate during publication
(`REACTIVE_REENTRANCY`); a batch callback that returns a promise is rejected
(`ASYNC_BATCH_UNSUPPORTED`).

Every command checks its input before it changes anything, so a refused command (an unknown
field, a repeated row key, a full table) leaves the document exactly as it was. Batches do not
copy the document to undo a failure. If a batch callback throws after some commands ran, those
commands are kept, the document settles and publishes once, and the error is thrown again. If
settling itself fails, for example on the evaluation budget or the graph limit, the session is
marked `broken` and refuses every later command; the record session then builds a new one from
the current rows. Python's `Document.batch` follows the same rules.

The browser checks a plan's shape (versions, limits, table limits, expression nodes and
currency sources) before it uses it. It does not hash the plan again: the plan and its
`model_schema_hash` come from the server in one response, a save sends the hash back, and the
server refuses a save whose hash differs from its own plan.

Python's `evlet.calc.Document` has the same commands, host inputs, `rule_states` and `table_states` in snake_case,
plus `replace_rows`, which the server uses to apply a saved table. Observation (`observe`,
`observeRules`) and `dispose` are browser-only, since the server settles a document once and
reads its snapshot.

Shared fixtures (`frontend/src/evlet/tests/finite-fixtures.json`) are generated by
`scripts/generate_finite_fixtures.py` from Python plans and results. The browser replays
them and must match what users see: values, states, causes, rule states, Link lookup
requests, refused commands and which results changed. Internal counters (formulas evaluated
or skipped, budget steps, revision numbers) are not compared, so each engine may order its
work its own way. Each engine has its own test that editing one row does not re-evaluate the
other rows.

## Limits

Expressions: 128 nodes, depth 32. Tables: depth 8, each collection its `max_rows` (default
100, at most 1,000), 5,000 owned rows per root. Graph: 50,000 nodes, 250,000 edges. Evaluation: 1,000,000 steps per batch.
Decimal text: 128 characters. Plans carry these limits and both runtimes refuse others.

