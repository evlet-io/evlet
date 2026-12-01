# Formula language

The finite-v1 formula language used by `compute=`, `initial=` and field rules.
[Calculations](../concepts/calculations.md) explains how formulas are compiled and run.

## Operators

The language is closed:

| Operation | Contract |
| --- | --- |
| `+ - * /`, unary `-` | Exact decimals. Division gives 18 places, HALF_UP. |
| Boolean in arithmetic | A Boolean field becomes exactly 0 or 1. Null is not False. |
| `table.sum("f")`, `count()`, `min("f")`, `max("f")` | Over the complete collection. `sum` of no rows is 0; `min`/`max` of no rows is null. |
| `.where(flag=True)`, `.where(row.amount > F("limit"))` | Typed predicates; several filters combine with AND. |
| `== != < <= > >=` | Typed. Ordering needs numbers. `True == 1` is a type error. |
| `& | ~` | Boolean predicates only. |
| `round(x, n)` | HALF_UP to a fixed scale 0..36, whatever the field's `rounding`. |
| `coalesce(x, fallback)` | Uses the fallback only when `x` is a ready null. |
| `safe_divide(a, b, default=d)` | Uses the default only when `b` is numeric zero. |
| `when(cond, a, b)` | `a` when `cond` is true, else `b`. `cond` is Boolean; `a` and `b` share a type. Only the chosen branch is evaluated, so only its errors count. A null or pending condition makes the result pending. |
| `date + days(n)`, `days(n) + date`, `date - days(n)` | A date. `n` must be a whole number; a fraction is `COMPUTE_TYPE_ERROR`. |
| `date - date` | The number of days between them, as a decimal. |
| `today()` | The current date, supplied by the host. |
| `F("link.field")` | A field of a linked record, through up to three Link fields. |

`D("0.05")` is an exact decimal literal. `F("name")` refers to a field on the same model,
including one declared later. `parent.name` is the immediate owner. `row.name` is only
valid inside `.where(...)`. There is no `parent.parent`, row indexing, string formula,
`if`, scan, allocation or callback. Python `if`, `and`, `or`, `not` and chained
comparisons on expressions raise `EXPRESSION_TRUTH_TEST`.

Field-to-field equality stays identity based so fields remain safe dictionary keys.
Compare two fields with `F("a") == F("b")`. `qty == 1` and `qty == None` build
expressions. A field compared with another field or `MISSING` keeps Python identity
semantics; comparing a field with any other value in plain code raises
`EXPRESSION_TRUTH_TEST` when truth-tested, so use `is` (`value is None`) there.

### Helpers

These helpers are shorthand. Each builds exactly the formula of its long form, so a model
rewritten with them keeps its plan and formula hash, and saved documents need no
recalculation. Import them from `evlet.calc`.

| Helper | Same formula as |
| --- | --- |
| `choose(F("stage"), {"won": 100, "lost": 0}, default=10)` | `when(F("stage") == "won", 100, when(F("stage") == "lost", 0, 10))`. Cases are checked in the order written. Without `default`, an unmatched value gives null. |
| `F("status").isin("new", "failed")`, or `isin(F("status"), "new", "failed")` | `(F("status") == "new") \| (F("status") == "failed")` |
| `is_empty(F("won_on"))` | `F("won_on") == None` |
| `has_value(F("contact"))` | `F("contact") != None` |
| `least(a, b, ...)` | `when(a <= b, a, b)`, repeated for each further value |
| `greatest(a, b, ...)` | `when(a >= b, a, b)`, repeated for each further value |
| `absolute(x)` | `when(x < 0, -x, x)` |

`is_empty` and `has_value` read better than `== None` and need no `# noqa: E711`. For a
Boolean filter on rows, `.where(recurring=True)` is the same formula as
`.where(row.recurring == True)`. `least`, `greatest` and `absolute` repeat their inputs in
the formula, so very long inputs count more than once toward the 128-node limit.
`absolute` is not called `abs` so importing it never hides Python's built-in `abs()`.

```python
probability = Percent(compute=choose(F("stage"), {"won": 100, "negotiation": 75, "proposal": 50},
                                     default=0))
payout = Currency(compute=least(F("claimed"), F("limit")))
```

Rounded shares are not reconciled automatically. Expose the difference as a named field
and validate or display it:

```python
allocated = Currency(compute=round(parent.amount * weight / parent.weights, 2))  # on the row
residual = Currency(compute=amount - shares.sum("allocated"))                    # on the document
```

## Dates

`Date` fields hold ISO `YYYY-MM-DD` values from 0001-01-01 to 9999-12-31. Dates compare
with `== != < <= > >=`. A result outside that range is `COMPUTE_RANGE_ERROR`. Mixed types
fail when the registry is built with `COMPUTE_TYPE_ERROR`: `date + 1`, `date * 2`,
`date + date`, `days(n)` on its own, `days(True)`, or a date compared with a number.
`DateTime` fields keep their earlier rules: they compare with `==` and `!=` and work in
`coalesce` and `when`, but they cannot be ordered or used in date arithmetic, and a Link
path cannot end at one.

```python
class Bill(Model):
    issued = Date()
    due = Date(compute=F("issued") + days(F("customer.credit_days")))
    age = Integer(compute=today() - F("issued"))
    overdue = Boolean(compute=today() > F("due"))
```

`today()` is an input, not a clock read inside the evaluator. The server supplies the date
in the instance timezone (`Instance(timezone="Asia/Dubai")` in the instance `config.py`; `UTC` by default). The browser
calls `setToday("2026-11-01")` on its document session; until it does, results that use
`today()` are pending. A stored result that uses `today()` keeps the date of its last save;
it is not refreshed when the day changes.

## Link paths

`F("customer.credit_days")` reads `credit_days` from the record that the `customer` Link
points to. A path follows at most three Links (`F("customer.region.country.vat_rate")`).
The registry rejects an unknown field (`UNSUPPORTED_EXPRESSION`), a step through a field
that is not a Link (`COMPUTE_TYPE_ERROR`), a field that is not stored, and more than three
Links (`CALCULATION_LIMIT_EXCEEDED`). Paths start on the declaring model; `parent.x.y` is
not supported, so relay the Link with `compute=parent.customer` first.

The evaluator never queries the database. Each plan table lists the `lookups` it needs
(`{"model": "customer", "fields": [...]}`), and the host supplies the values:

* The server reads them inside the save transaction, one query per looked-up model per
  Link step, before it validates the document. It reads stored values with full access, so
  a stored result never depends on who saved it.
* The browser calls `lookupRequests()` for the `[model, id, fields]` still missing and
  `setLookups(model, id, values)` with what it read. Only results on those paths are
  recalculated.

A null Link at any step gives a ready null for the path. The usual rules then apply:
arithmetic with null stays pending (`COMPUTE_INPUT_MISSING`) and does not become null, so a
stored `due` over a missing customer blocks the save. Use `coalesce` or `when` to choose a
value instead. A Link value without supplied lookups is pending.

A stored result that reads a Link path keeps the value from its last save. When the linked
record changes, the stored value is updated on the next write of the document, not before.
The formula hash does not track linked values, so such documents are not reported as
needing recalculation.

## Field types in expressions

`Percent` and `Duration` are numbers: a percentage is its value (`5` for 5%), so divide by
100 yourself; a duration is whole seconds (`PT1H30M` is 5400), in a browser session too.
`Phone` is text. `Time`, `Tags` and `Reference` fields cannot be read by, or be the
target of, a calculation or an initial (`UNSUPPORTED_EXPRESSION`), and a Link path cannot end
at one. Rules can be declared on them; the rule reads other fields.

## Writers, scales and rounding

* A computed field has one writer: it cannot also have a default, fetch, query or initial.
* A result is quantized to the target field's scale with the field's `rounding`:
  `"half_up"` (ties away from zero) or `"half_even"` (ties to the even digit). The default
  is `"half_up"` for `Currency` and `Integer` and `"half_even"` for `Decimal`. So
  `Currency(compute=qty * rate)` that yields `1.005` stores `1.01`, and
  `Decimal(scale=2, compute=x)` stores `0.12` for `0.125`. Set it per field:
  `Currency(rounding="half_even", compute=...)`.
* A `Currency` result rounds to the decimal places of its own currency, resolved for each row
  from its currency source: `Currency(currency="currency", compute=qty * rate)` stores `2.000` in
  KWD, `2.00` in AED and `2` in JPY for `1.9995`, and a change of the currency recalculates it.
  Intermediate values stay exact, so nothing rounds twice. Prefer an intermediate Currency field
  to `round(x, 2)`, which hard-codes the places
  ([Decimal places per currency](../guides/currencies.md#decimal-places-per-currency)).
* Range errors stay errors: a value that does not fit the column, or a rounded value
  outside the field's `minimum` or `maximum`, is `COMPUTE_RANGE_ERROR`.
* `round(x, n)` always rounds half up. Use it for an intermediate step or a different scale.
* `Decimal(scale=None, stored=False, compute=...)` keeps the full bounded value for
  intermediates. It is never rounded, and it cannot be stored or edited.
* Legacy string formulas keep their own rules and do not use `rounding`.
* `stored=False` fields are calculated but are not SQL columns.
* `default=Ref("parent.warehouse")` copies the value once on creation; it is not live.
  `default=CurrentUser` copies the signed-in user (see the Permissions section of
  [Permissions](../concepts/permissions.md)).
  Use `compute=parent.warehouse` for a live relay.

