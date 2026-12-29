# Validation

What must be true of a record is checked on the server, on every write from anywhere: the screens, your own pages, the
API, imports and app code. Simple rules are field options. Anything that depends on more than one value is a
`@validate` method.

```python
from evlet import Child, Currency, Date, Decimal, Model, Percent, Select, Table, Text, ValidationError, validate

class Deal(Model):
    class Line(Child):
        qty = Decimal(scale=2, default=1, minimum=0)
        rate = Currency(default=0)

        @validate
        def priced(self):
            if self.qty and not self.rate:
                raise ValidationError({"rate": "Enter a rate"})

    title = Text(required=True, max_length=120)
    stage = Select(("open", "won", "lost"), default="open")
    discount = Percent(default=0, minimum=0, maximum=50)
    lost_reason = Text()
    starts_on = Date()
    ends_on = Date()
    lines = Table(Line, min_rows=1)

    @validate
    def lost_deals_say_why(self):
        if self.stage == "lost" and not self.lost_reason:
            raise ValidationError({"lost_reason": "Say why the deal was lost"})

    @validate
    def dates_in_order(self):
        if self.starts_on and self.ends_on and self.ends_on < self.starts_on:
            raise ValidationError({"ends_on": "Must be on or after the start"})
```

* **Field options** are `required`, `minimum`, `maximum`, `max_length`, `unique`, `scale`, a Select's choices, a Link's
  `filters`, a Table's `min_rows` and `max_rows`, and `validator=` for a function of the value alone
  ([Fields](../reference/fields.md)).
* **`@validate` methods** run last, after the values are worked out, so they see what will be saved. They only
  check: assigning raises. `self.is_new` and `self.before` (the record as saved) tell a new record from a change.
* **Errors go to a field.** `ValidationError({"field": "message"})` shows under that field, and `{"_form": "message"}`
  over the whole form. In a row's method the names are the row's own. The save is a 422 and writes nothing.
* **Previews run them too**, so a form shows the same message before it is saved. A preview comes while a form is half
  filled: check that a value is there before comparing it.

## Rules that change with other values

| You want | Write |
| --- | --- |
| A field that is required only sometimes | A `@validate` that raises under the field, as `lost_deals_say_why` above |
| A field nobody may change after something happened | A `@validate` that compares with `self.before`, below |
| A field that is emptied when it no longer applies | `derived=True` if people never type it; otherwise refuse the value in `@validate` |
| A whole document that cannot be changed | A `lock=True` step of its [State](states-and-moves.md#ordinary-writes-and-locks) |
| A value a move must ask for | `ask=("lost_reason",)` on the [move](states-and-moves.md#values-a-move-asks-for), with a `@validate` for the target state |
| A starting value from a linked record | [`fetch=`](../concepts/calculations.md#copies-from-a-linked-record) |
| A field a role may not see or change | The role's `read_fields` and `write_fields` ([permissions](../concepts/permissions.md)) |
| A field shown only in some cases | Nothing in the model: the page that shows it decides ([custom pages](custom-pages.md)) |

```python
@validate
def signed_price_stays(self):
    if self.before and self.before.signed_on and self.price != self.before.price:
        raise ValidationError({"price": "The price cannot change after signing"})
```

## What a check can read

`self` holds the document, its rows and the parent of a row (`self.parent`). `self.context` reads other records with the
caller's permissions (`self.context.list(...)`, `get`), but has no write session: a check cannot change anything. What
has to be posted elsewhere belongs in [`@release`](hooks-and-releases.md#hooks).

A message can reveal a value. Do not name a field in it that some role may not read.

## Checks on another app's model

An app adds checks to a model it does not own with [`Extend`](extend-a-model.md). They only add: they run after the
model's own.
