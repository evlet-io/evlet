# Conditions

A condition is a yes or no question about a record as it is saved. It is declared in Python with names from
`evlet.calc`, checked when the app starts, and evaluated with exact numbers and no other code running.

| Where | Decides |
| --- | --- |
| `State.Move(..., when=...)` | Whether the move is offered and accepted |
| `State.Level(..., when=...)` | Whether an approval level is needed |
| `State.Remark(..., required_when=...)` | Whether the move needs a remark |
| `@action(..., available_when=...)` | Whether the action is offered and accepted |
| `Sum(..., where=...)`, `Count(where=...)` and the other [measures](../guides/measures.md#where-conditions) | Which records count (a smaller set, listed there) |

```python
from evlet.calc import D, F, coalesce, is_empty

when=F("total") > 0
when=(F("docstate") == "issued") & ~F("on_hold")
when=lines.where(approved=False).count() == 0        # lines = Table(Line), declared above
when=coalesce(F("discount"), D("0")) <= F("customer.max_discount")
```

A condition never fills or checks a field. Values are worked out in [`derive()`](../guides/derived-values.md) and
rules about them are [`@validate`](../guides/validation.md) methods.

## What it reads

| Write | Reads |
| --- | --- |
| `F("total")` | A field of the record. A State or Select compares with its key |
| `F("customer.credit_limit")` | A field through Links, at most three deep |
| `lines.sum("amount")`, `.min("due")`, `.max("due")`, `.count()` | The rows of a Table declared above in the class |
| `lines.where(taxable=True).sum("amount")` | The rows that match |
| `D("0.05")` | An exact number. Integers may be written plainly; a float is refused |

It cannot read Tags, MultiSelect, Reference, Time, RichText or Image fields, and a path cannot end at a DateTime
or at a field that is not stored.

## Operators and helpers

| Write | Meaning |
| --- | --- |
| `==`, `!=`, `<`, `<=`, `>`, `>=` | Comparisons. `== None` and `!= None` ask whether the field is empty |
| `&`, `\|`, `~` | And, or, not. Put each comparison in brackets |
| `+`, `-`, `*`, `/` | Exact arithmetic between numbers |
| `coalesce(a, b, ...)` | The first value that is not empty |
| `is_empty(x)`, `has_value(x)` | Whether a value is missing |
| `isin(x, "a", "b")`, `F("x").isin("a", "b")` | Whether it is one of these |
| `F("due_on") - F("issued_on")` | Days between two dates |
| `F("due_on") + days(30)` | A date some days later or earlier |
| `today()` | Today, in the instance's time zone |

Python's `and`, `or`, `not`, `in` and chained comparisons do not work on conditions and raise an error that says what
to write instead.

## Empty values

Comparing or adding an empty value gives no answer, and only a clear yes counts. So with an empty amount,
`when=F("amount") <= 1000` keeps the move unavailable, and an action is refused. For a remark and an approval level it
works the other way for the document: without an answer the remark stays optional and **the level is skipped**. Say what
empty means wherever it matters: `coalesce(F("amount"), 0) <= 1000`.

## Who sees it

The schema shows a condition only to roles that may read everything it reads. Other roles get a general reason, such
as `the condition for this move is not met`. The server decides it the same way for everybody.

## Limits

A condition has at most 128 parts and nests at most 32 deep. An unknown field, a wrong type or a larger condition
fails when the app starts, with a message that names the model and the field.
