# Currencies

Currency fields hold exact amounts. This page covers where a field gets its currency code, how
many decimal places each currency has, and how amounts show.

## Where a Currency field's code comes from

`currency=` on `Currency` says which currency code the forms and lists show beside the amount.
It is display metadata only: Evlet never converts amounts. It takes one of four forms:

```python
class Invoice(Model):
    company = Link(Company)
    currency_code = Select(["AED", "USD"], default="AED")
    fee = Currency(currency="AED")                               # a fixed ISO 4217 code
    total = Currency(currency="currency_code")                   # a Text or Select field on the record
    paid = Currency(currency="company.company_currency")         # a field of the record a Link points at
    budget = Currency(currency="settings.billing.currency")      # an app setting ("For everyone")
```

| Form | Checked | In `/api/schema` | The browser |
| --- | --- | --- | --- |
| `"AED"` | three capital letters | `"currency": "AED"` | shows it |
| `"field"` | when the registry is built: a `Text` or `Select` field of the model | `"currency_source": {"field"}` | reads the field and follows it as it changes |
| `"link.field"` | when the registry is built: a `Link` of the model and a `Text` or `Select` field of its target | `"currency_source": {"link", "field", "model"}` | reads the linked record through the list route (batched with Link titles) and follows the Link |
| `"settings.app.key"` | the app's settings are read on each `/api/schema` request | `"currency": <the setting's value>` | shows it |

The source field must stay readable (not `hidden=True`), since the browser reads the code from each
record. To keep it out of list and Table columns, declare it with `column=False`
([More field types](../reference/fields.md#more-field-types)); the amounts keep showing in its currency.

The schema is resolved for the person asking. A field or linked field they cannot read is left
out, and so is a setting that is not declared (the server logs it). A value that is not three
capital letters is ignored. In every such case, and when the source is empty, the browser shows
AED. The setting's value reaches everyone who can read the model, so use a setting that names a
currency, not one that holds anything private. Before an instance is initialized the setting's
declared default is used.

The code is shown as `AED 25,200.00` unless the site changed how that code looks: a text or image
symbol, before or after the amount ([Currencies in Controls](#currencies-in-controls)).

## Decimal places per currency

Each currency code has a number of decimal places from 0 to 6. The default is the code's ISO 4217
minor unit: AED, USD, EUR and most others have 2, KWD, BHD, OMR, JOD, IQD, LYD and TND have 3, JPY,
KRW, VND, CLP, ISK, UGX and the CFA francs have 0, CLF and UYW have 4. A code ISO does not list has
2. An admin changes a code's places, or adds a code such as a client's own unit with 5, in Controls,
Currencies ([Currencies in Controls](#currencies-in-controls)).

| Where | What the places decide |
| --- | --- |
| Writes (forms, the API, trusted `tx.create`/`update`, ledger `insert_many`, Effects) | An amount with more places than its currency has is refused: `Use at most 3 decimal places for KWD`. It is never rounded silently |
| Finite calculations (`compute=`, `initial=`), table sums, totals | The result rounds to its currency's places with the field's `rounding` ([Writers, scales and rounding](../reference/formulas.md#writers-scales-and-rounding)) |
| Legacy string formulas | Round half even to the record's currency |
| `derive()` | Round yourself with `round_money(value, code)`; an amount left with too many places is refused like any write |
| Lists, forms, cards, totals, measures, reports, print, CSV | Exactly the currency's places: `KWD 1.500`, `JPY 1,500` |

The currency an amount is in comes from its [currency source](#where-a-currency-fields-code-comes-from),
read for each record: a field of the record, a field of the linked record (read in the same
transaction), an app setting, or a fixed code. An amount with no currency source, or whose source is
empty, has 2 places, as before. A Table row reads its document's currency through a field of its own,
for example `currency = Text(max_length=3, compute=parent.currency)` with
`amount = Currency(currency="currency", compute=qty * rate)`.

Trusted code reads the same table:

```python
from evlet import currency_decimals, round_money

currency_decimals("KWD")                      # 3, or what the site set in Controls
round_money(Decimal("0.50615"), "KWD")        # Decimal("0.506"), half up like Currency fields
round_money(net * rate, self.currency, "half_even")
```

Inside a request, job, action, `derive()` or transaction they read the site in use; anywhere else
they use ISO 4217, or the setting you pass as `displays=`. Never hard-code 2 for money.
`round_money` rounds half up unless you pass `"half_even"`. `currency_unit(code)` is the smallest
amount, `Decimal("0.001")` for KWD, so a tolerance can scale with the currency:
`abs(difference) <= 5 * currency_unit(code)`.

**One source of truth.** The framework's table (Controls, Currencies) is the only place a currency's
places live. An app with its own currency list does not keep a second `decimals` field: it reads
`currency_decimals(code)`, and when its list adds a code or changes places it writes them to the
framework with `set_currency_decimals(app, {"XCL": 4}, actor="finance")`, from an action, job or
script (it saves Controls in its own transaction, so not from inside `derive()`). It keeps other codes
and symbols as they are, and lowering is refused like in Controls.

**Money in `Currency` fields.** Keep amounts in `Currency` fields with a currency source, not in
`Decimal(scale=...)`: only Currency amounts get their currency's places on writes, in calculations and
on screen. An app that stored money in `Decimal` moves it with one migration per field, which
multiplies each stored value exactly (by 100 from scale 4) inside the migration transaction:

```python
Migration("0002_money", AlterField("posting", "amount", Currency(currency="currency")))
```

The step checks each value against the 6 stored places, not against its currency, so round values
with `round_money` first if any carry more places than their currency has.

**Storage.** Every Currency amount is stored as a signed 64-bit count of millionths, whatever its
currency, so changing a currency's places never rewrites stored values: the largest amount is
9,223,372,036,854.775807 either way. Raising a currency's places takes effect at once. Lowering
them is refused while a stored amount in that currency has more places; `round_stored_money(app,
code, places, actor=...)` is the explicit step that rounds those amounts half up and then lowers
the places. Rounding changes stored values, so a document's total may no longer equal the sum of
its rounded lines until it is recalculated; the Activity keeps what it recorded, and
rows of append-only ledgers are never changed (the step refuses instead). Values still travel as
decimal strings with at least 2 places: `"12.50"`, `"1.500"` reads `"1.50"`, `"0.12345"`.

**Moving an older database.** A database that stores amounts as hundredths is moved once: Evlet
multiplies every stored Currency amount (app fields, Controls
fields and ledger rows) by 10,000 in one transaction, with exact integer arithmetic, records the
new scale in `evlet_money` and rewrites the saved schema; an amount too large for 6 places names its
record and changes nothing. An instance does this only in `evlet migrate`, after its backup
(framework step `0007_money_scale`); serving it before that is refused. An application that is not
an instance does it on startup, like its other framework steps, or in `database.migrate()` before any
app migration runs. Applied migration checksums do not change: a
Currency field's scale belongs to the framework and checksums as 2, and saved documents keep their
calculation version, so they stay editable after the move (also when a formula reads the Link its
currency comes through, such as `customer` for `currency='customer.currency'`).

`Table(Line, totals=("net_total", "discount_percent", "discount_amount", "tax_total", "grand_total"))`
names fields of the model that owns the table, in display order, to show as a stack under it: a
document's Net total, Discount, Tax and Grand total ([Record layouts](record-layouts.md)). They are
ordinary fields: nothing new is stored and no calculation changes. Defining the model fails, naming
the model, the table and the field, when a name is not a field of that model, is a Table, is
`hidden=True`, is listed twice, or is already in the totals of another Table.

`Percent` and `Duration` work as numbers in finite expressions; `Phone` works as text.
`Time`, `Tags` and references cannot be used in calculations.

## Currencies in Controls

How each currency code is shown on this site. A `Currency` field's code says which currency an amount
is in ([Where a Currency field's code comes from](#where-a-currency-fields-code-comes-from)); this page says how
that code looks beside the amount:

- **Symbol**: text of 1 to 8 characters, such as `$`, `€`, `د.إ` or `AED`, or a small image.
- **Position**: before or after the amount.
- **Spacing**: a space between the symbol and the amount, or none.
- **Match the text colour** (images only): the image's shape is painted in the text colour, so a
  one-colour symbol reads in light and dark themes. Turn it off for a symbol with its own colours.
- **Decimals**: 0 to 6 places, ISO 4217 by default (AED 2, KWD 3, JPY 0). **Add currency** adds a
  code that is not listed, such as a client's own unit with 5 places.

A code that is not listed shows as it always has: the code, a space, then the amount
(`AED 1,234.50`), with its ISO places. Separators follow each person's region, and amounts are
never converted.

Raising a code's decimals takes effect at once. Lowering them is refused with 409 while a stored
amount in that code has more places, naming how many and the first one; nothing is saved. To lower
them anyway, round those amounts first with the explicit, audited step
`round_stored_money(app, "AED", 2, actor="finance-admin")`, which rounds them half up and then saves
the new decimals ([Decimal places per currency](#decimal-places-per-currency)).

It lives in Controls, not Settings: Settings is each person's own account, while this changes what
everyone on the site sees, like the other site-wide settings here. It is the setting
`display.currencies` (`{"AED": {"symbol", "image", "position", "space", "tint", "decimals"}}`, only the changed
codes, at most 30), saved through the change bar with the others. Every save writes an audit row
(area `Display`, "Changed AED") whose before and after name each image by type, size and a short
hash, never its bytes. **Reset to default** removes one code; **Reset all to default** removes the
setting. Only admins change it: other roles that open Controls see the page read only, and the
server answers their save with 403. The preview uses the unsaved draft.

**Images** are PNG or WebP, at most 32 KB and 128 x 128 pixels. The type is read from the bytes,
never from the file name or the declared type: a file that only starts like a PNG is refused (every
chunk and checksum is checked), and SVG is never accepted because it can carry script. The image is
kept in the setting as a `data:` URI, like the images of a stored print design, so it needs no file
storage and reaches every process with the setting.

Where the display applies:

| Place | What shows |
|---|---|
| Forms | The symbol at rest, and in the input's side box on its side (the box moves to the end for a suffix) |
| Lists, boards, record summary and child table totals, measures, reports | The symbol before or after the amount |
| Print designs and PDFs | `money()` and every Currency value; an image is embedded in the PDF |
| Filter chips, history, titles and other text-only places | A text symbol, or the ISO code for an image |
| Report CSV | The plain number, never a symbol or an image; a currency column names its code in the header, `Total (AED)` |

On screen an image sits at text height on the number's baseline, with the ISO code as its `alt` text
for screen readers and copying. A right-to-left symbol such as `د.إ` is isolated so it stays on its
side of the digits. `/api/schema` sends the changed codes as `currency_display`, and the places of
every code that does not have 2 as `currency_decimals` (`{"JPY": 0, "KWD": 3, ...}`), so the browser
formats without another request; people see a change on their next page load.

Trusted code can set it the same way, checked and audited:

```python
from evlet import set_currency_display

set_currency_display(app, {"AED": {"image": Path("dirham.png"), "position": "prefix", "tint": True}}, actor="setup")
```

An image may be a `data:` URI, bytes or a `Path`. `None` resets every code. The Playground uses it
to show AED with a placeholder coin image. Evlet does not ship the UAE dirham symbol: download the
official file from the Central Bank of the UAE and upload it here.

