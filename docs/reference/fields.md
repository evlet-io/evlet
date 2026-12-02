# Fields

```python
from datetime import date, datetime, timezone
from evlet import Boolean, Date, DateTime, Decimal, Email, LongText, Model, Select, URL

class Contact(Model):
    active = Boolean(required=True, default=True)
    joined = Date(default=date.today)
    recorded = DateTime(default=lambda: datetime.now(timezone.utc))
    rate = Decimal(scale=4, minimum="0", maximum="100")
    category = Select(["customer", "supplier"], default="customer")
    email = Email()
    website = URL()
    notes = LongText()
```

- `Text`, `Integer`, `Currency`, and `Link` remain available. `Integer` and decimal
  fields support `minimum` and `maximum`; fields support `required`, `default`,
  `unique`, `index`, and an optional `validator` callable.
- `Decimal` has a fixed scale from 0 to 9, defaulting to 4. It stores scaled signed
  64-bit integers and returns decimal strings. Floats, nonfinite numbers, extra
  fractional digits, and out-of-range values are rejected. `Currency` stores every
  amount at 6 places and allows as many decimal places as its currency has
  ([Decimal places per currency](../guides/currencies.md#decimal-places-per-currency)). Typed values are never
  rounded, and amounts are never converted between currencies.
- `Boolean` accepts actual booleans. `Date` accepts a Python date or `YYYY-MM-DD`.
  `DateTime` requires a timezone-aware datetime or ISO string and normalizes it to
  UTC with six fractional digits. Naive datetimes are rejected.
- `Select` accepts a declared string choice. `Email` performs a basic address
  syntax check, not mailbox verification. `URL` accepts absolute HTTP/HTTPS URLs.
  `LongText` defaults to a 65,535-character limit, which can be overridden.
- `RichText(max_length=20000)` holds formatted text: headings, lists (nested up to three
  levels, with checklists), quotes, code, dividers, bold, italic, underline, strike, inline code,
  links (http, https and mailto) and line breaks. The value is HTML. Every write, from any route or
  from Python, goes through the server's allowlist sanitiser (`evlet/richtext.py`, standard
  library `html.parser`): other tags and attributes, scripts, styles, event handlers and unsafe
  URLs are removed, and the stored HTML is canonical. `max_length` counts the plain text; the HTML
  may be ten times as long (at least 4,096 characters). A document with no text is stored as null,
  so `required=True` works. The field uses two columns, `<name>` (HTML) and `<name>_text` (the
  plain-text extract that search, filters and list cells use); it cannot be unique or indexed.
- `Image()` holds one image, such as an item photo or a company logo. See [Image fields](../guides/attachments-and-images.md#image-fields).
- Field rules decide when a field applies, is required, is locked or shows: `applies_when=`,
  `required_when=`, `locked_when=` and `visible_when=`, finite Booleans such as `F("stage") == "lost"`.
  A `Table` takes `applies_when=` and `visible_when=` too. `visible_when` is display only; see
  [Field rules](../guides/field-rules.md#field-rules).
- Omitted values use defaults; explicit `None` stays null unless required.
  Callable defaults run when a new record is constructed. A partial update keeps
  omitted values, including their original defaults.
- A field validator receives the cleaned non-null value and raises `ValueError`
  on rejection. Decorate a method with `@validate` for cross-field rules and raise
  `ValidationError({"field": "message"})`. Both creation and updates run validation.
  `@validate` is for checks only, and the record is read only while it runs: it runs last, after calculations, so a value it assigns
  skips cleaning, calculations and the save response. Values a document builds for itself go
  in `derive()` ([Derived values](../guides/derived-values.md)).
  Records remain immutable snapshots; change them through the database API.

## More field types

```python
from evlet import Currency, Duration, Integer, Model, MultiSelect, Percent, Phone, AnyLink, Tags, Text, Time

class Visit(Model):
    phone = Phone()                       # "+971 50 123 4567" is stored as "+971501234567"
    discount = Percent(default="0")       # two places, 0 to 100 unless minimum/maximum are given
    starts = Time()                       # "09:30" or "09:30:00", no timezone
    length = Duration(default=0)          # "PT1H30M" or 5400; returned as "PT1H30M"
    labels = Tags()                       # ["vip", "north"]
    days = MultiSelect(["mon", "tue", "wed"], default=["mon"])  # ["mon", "wed"], in the order of the choices
    nights = Integer(default=1, suffix="nights")  # suffix: a unit shown after the input
    about = AnyLink()                     # {"model": "customer", "id": "01hc1sd9vc1ye"}, any registered model
    fee = Currency(currency="AED")        # a fixed code; see "Where a Currency field's code comes from"
    code_field = Text(default="AED")
```

| Type | Storage | Rules | Filters |
| --- | --- | --- | --- |
| `Phone` | TEXT, 32 characters | digits, spaces, `+`, `-` and parentheses, 3 to 15 digits; a number starting with `+` is stored in E.164 form | text filters |
| `Percent` | scaled INTEGER like `Decimal` | scale 2, default bounds 0 to 100 | number filters |
| `Time` | TEXT `HH:MM:SS` | no timezone, whole seconds | equality and order |
| `Duration` | INTEGER seconds | ISO 8601 days, hours, minutes and seconds (`P1DT2H`, `PT90M`) or whole seconds, 0 or more | number filters; values in either form |
| `Tags` | TEXT JSON array | at most 20 distinct tags (ignoring case) of 1 to 40 characters, without quotes, backslashes, commas or control characters; a text value is split on commas | `contains` matches one whole tag exactly, including case (duplicates are detected ignoring case); equality matches the whole list |
| `MultiSelect` | TEXT JSON array, like `Tags` | some of its choices, each once, saved in the order of the choices | `contains` matches one choice; equality matches the whole list |
| `AnyLink` | two columns `<name>_model`, `<name>_id`, no SQL foreign key; `index=True` indexes both columns together (not `unique`) | a registered model and a record that exists, checked when the value changes | equality with `{"model", "id"}` and `isnull` |
| `State` | TEXT like `Select` | one of its states; set only to the default on create, then changed only by its rules; at most one per root document, always named `docstate` (label "Status" unless declared); see [States and moves](../guides/states-and-moves.md) | text filters |
| `Sequence` | TEXT, null until assigned, unique with its scope fields | a document number such as `INV-{year}-{n:05}` written only by the engine on create or when a move enters `assign_on`; root documents only; see [Document numbers](../guides/sequences.md) | text filters |

Every field takes `help_text=` and `tooltip=`, both text. Forms show `help_text` in grey under
the input (an error takes its place while there is one) and `tooltip` behind a small ? icon at
the right end of the input, on hover and keyboard focus. The icon shows only when `tooltip` is
set. Controls can change both, and its code export writes them back:

```python
reference = Text(help_text="The number printed on the invoice.",
                 tooltip="Use the customer's purchase order number if they ask for one.")
```

## Field controls and defaults

Every field type has a matching control. Text, Email, URL, and Date use matching
inputs. LongText uses a multiline input; Select uses declared choices. Required
Boolean uses a checkbox and nullable Boolean also offers an unset state. Currency
and Decimal remain strings throughout editing and submission. DateTime accepts
an ISO value with an explicit timezone, preserving the backend's UTC contract.

Fields accept optional `label`, `help_text`, `placeholder`, `hidden`, and
`read_only` arguments. These are neutral metadata, with no browser component names.
A hidden field is omitted from generated forms, lists, and details. It remains
available through the API; hiding is not a permission boundary. A read-only field
is disabled in the renderer, and HTTP POST/PATCH rejects attempts to set it.
Server Python code can still set it. Required hidden or read-only fields need an
appropriate server default or application-owned creation path.

Static defaults are serialized into the schema without changing their types.
Callable defaults are marked as callable and are never evaluated while generating
metadata. An untouched default is omitted on create so the server applies it.
Edits send only fields the user changed. Clearing an optional input sends null;
changing a required value to an invalid value leaves validation to the backend.
Failed saves retain entered values and show errors alongside the matching fields.

Browser integer input supports JavaScript's safe integer range (up to
9,007,199,254,740,991 in magnitude). Larger stored integers are marked as outside that
range. Record ids are not numbers in the browser: they travel as 13-character text ids
(see [Record ids](models.md#record-ids)), so every record can be read, changed
and deleted. Decimal and Currency values do not
have this browser number limitation because they remain strings.

## Reactive help text

`help_text` may name fields in braces. The browser fills them in from the record's values as they
change, with no request: `{uom}` is a field of the same record or Table row, and on a Table row
`{parent.currency}` is a field of the record that owns the Table. A value reads as the record shows it:
a choice by its label (`box` reads `Box`), a Link by its record's title, a number at its scale. While
any named value is empty the help text reads empty, so `"per {uom}"` never shows `"per "`. `{{` and `}}`
are literal braces.

```python
class Line(Child):
    item = Link(Item, required=True)
    uom = Select(['nos', 'box'], default='nos', label='Unit')
    rate = Currency(currency='AED', help_text='per {uom}')        # "per Box" under each row's rate
    note = Text(help_text='For {parent.customer}')                 # the owning record's customer, by title

class Order(Model):
    customer = Link(Customer)
    lines = Table(Line)
    total = Currency(currency='AED', compute=lines.sum('rate'), help_text='Invoiced to {customer}')
```

**Subtext in Table rows.** A help text that names fields shows in a child table as a small grey line
under the cell's value, filled in from that row; the row keeps its 35 px height. A plain help text
says the same thing on every row, so the grid leaves it out and the row editor shows it under the
input, as forms do. On a form, both kinds read under the input.

**Checked when the class is defined.** A stray brace, a name that is not a field name, `{uom}` when the
model has no field `uom`, `{parent.x}` on a model that is not a Table row, and `{parent.x}` when the
record that owns the Table (checked when its class declares the `Table`) has no field `x` raise
`ValueError` naming the model and field. Controls checks help text it saves the same way. The schema
lists the names in `help_fields` (`["uom", "parent.currency"]`); a plain help text has none.

There is no Python-computed help text: everything a description needs is a value already in the
browser, and a request per keystroke would make the line lag behind what people type. A text that
needs server data belongs in a `fetch=` or calculated field, which the template can then name.

Every field takes `suffix=` (at most 20 characters), a unit the forms show in a box after the
input and after the value at rest, such as `"%"` or `"days"`. It is display metadata only, like
`prefix` on a UI control. `Percent` fields always show `%`; a `Decimal` with `suffix="%"` looks
the same and keeps its own scale.

`Integer(grouping=False)` shows the number without thousands separators, for numbers that are not
amounts, such as a year (`2023`, not `2,023`) or a code. It is display only: storage and migrations
are unchanged, and an edit accepts the number either way.

`Decimal(scale=6, display_scale=2)` shows the value with at most two decimal places and no trailing
zeros, so a counter stored as `0.000000` shows `0` and `1.500000` shows `1.5` (with
`display_scale=6`, only the trailing zeros go). It is display only: the value is stored, validated,
calculated and sent at `scale`, an edit shows every place it holds, and migrations are unchanged.
It takes 0 up to the field's `scale`, on a Decimal or Percent; a Currency shows its currency's places.

Every field, and a `Table`, takes `copy=` (default `True`). `copy=False` means the browser's
Duplicate action never copies this value or these rows into the new record, for example a unique
customer reference. It must be `True` or `False` (a `ValueError` otherwise). It is display
metadata only: the field's stored definition, migrations and their checksums ignore it, frozen
migration copies leave it out, and the Controls code export keeps it as written
([Duplicate](ui-record-page.md#duplicate)).

Every field except a `State` takes `standard_filter=` (default `False`). `standard_filter=True` puts a
small input for the field in the bar above the model's list, so people filter by it without opening
the filter panel; a date is a from–to range ([Standard filters](../guides/lists.md#standard-filters)). It must be
`True` or `False`, on a visible field the list can filter on (a `ValueError` otherwise); a `State` is
filtered by `Meta.list_tabs` instead. It is display metadata only, like `copy=`.

```python
class Project(Model):
    customer = Link(Customer, standard_filter=True)
    starts_on = Date(standard_filter=True)
```

Every field takes `column=` (default `True`). `column=False` leaves the field out of a list's
default columns (when the model has no `Meta.list_fields`) and out of a Table grid's default
columns. The field still shows on the record form and the row editor, a person can show it again
from the grid's Columns menu, and `Meta.list_fields` may still name it. It is display metadata only,
like `copy=`: the value still travels with each record and permissions, storage and migrations
ignore it. The typical use is a currency source, whose code already shows beside each amount:

```python
class Line(Child):
    currency_code = Text(compute=parent.currency_code, max_length=3, column=False)
    net = Currency(currency="currency_code", compute=F("qty") * F("price"))
```

Any editable field may declare `versioned=False` so that ordinary writes can still change it
while its document is in a locked step (for example remarks).

`AnyLink` is the field type;
`Ref("parent.warehouse")` is a declared path for defaults and filters, not a field. A reference cannot be unique, indexed,
ordered or followed in a filter path, and its columns must not collide with other fields.
Reading a reference needs read access to its target record: otherwise the value is shown
as null, including the model it names. HTTP filters on a reference need read access without
row scope to the model named in the filter value (`{"about": {...}}` or `about__eq`), and to
every model for any other form such as `isnull`. Renaming a reference with `RenameField`
renames both columns. `Database.related()` does not
follow references; read the target with `get`.

