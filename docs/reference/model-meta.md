# Model Meta options

`class Meta` inside a model holds its options. Every option is optional, and an unknown option
fails when the registry is built. Options shape screens, lists and storage; presentation options
do not change the stored schema or need a migration.

| Option | What it sets | Page |
| --- | --- | --- |
| `label` | The model name people see. Default: the class name split into words. | [model meta](model-meta.md#labels-lists-and-search) |
| `plural` | The plural label. Default: label plus `s`, `es` or `ies`. | [model meta](model-meta.md#labels-lists-and-search) |
| `description` | One line shown on the list and in Help. | [model meta](model-meta.md#labels-lists-and-search) |
| `title_field` | The field that gives each record its title. | [models](models.md#name-and-title) |
| `list_fields` | The default list columns, at most eight. | [model meta](model-meta.md#labels-lists-and-search) |
| `search_fields` | The fields list search matches, at most eight. | [search and link options](../guides/search-and-link-options.md) |
| `option` | What each Link option shows for this model. | [search and link options](../guides/search-and-link-options.md#what-each-option-shows) |
| `layout` | Sections, `Main` blocks and Tables of the record page. | [record layouts](../guides/record-layouts.md) |
| `calculation_language` | The formula language version, `"finite-v1"`. | [calculations](../concepts/calculations.md) |
| `numeric_profile` | The numeric profile of the calculation plan. | [calculations](../concepts/calculations.md) |
| `measures` | Declared aggregates shown as stat cards and served over HTTP. | [measures](../guides/measures.md#declared-measures) |
| `key_fields` | The fields that identify a record, in its header. | [model meaning](../concepts/model-meaning.md#key-fields) |
| `relations` | Related records of other models. | [model meaning](../concepts/model-meaning.md#relations) |
| `attachments` | Whether records keep files, and their limits. | [model meaning](../concepts/model-meaning.md#attachments) |
| `activity` | `Activity(...)` or `None`: the record history. | [activity](../guides/activity.md) |
| `naming` | `Naming(...)`: how the record `name` is assigned. | [sequences](../guides/sequences.md#naming-series) |
| `mail` | `Mail(match=..., kind=...)`: the Email fields a personal mailbox matches. | [connectors and mailboxes](../guides/connectors-and-mailboxes.md) |
| `title` | A title template with fields in braces, such as `"{first_name} {last_name}"`. | [models](models.md#name-and-title) |
| `open_in` | `"page"` or `"panel"`: where a record opens from the list. | [ui record page](../reference/ui-record-page.md#what-a-side-panel-shows) |
| `api` | `"full"`, `"read"` or `None`: how much of the model callers reach. | [http api](http-api.md#how-much-of-a-model-callers-reach) |
| `period` | The Date field that closed periods lock. | [closed periods](../guides/closed-periods.md) |
| `period_scope` | The field a period lock is kept per. | [closed periods](../guides/closed-periods.md) |
| `autosave` | Whether unsaved edits are kept when a person leaves a record. | [ui record page](ui-record-page.md#unsaved-changes) |
| `status` | The Select or State shown as the status badge. | [states and moves](../guides/states-and-moves.md#metastatus) |
| `board` | The State a board view groups records by. | [lists](../guides/lists.md) |
| `list_tabs` | The field whose values make the list's tabs. | [lists](../guides/lists.md#list-tabs) |
| `list_tab` | The tab a list opens on. | [lists](../guides/lists.md#list-tabs) |
| `summary` | `False` leaves out the summary strip under the record header. | [ui framework](ui-framework.md#what-the-model-decides) |
| `side_blocks` | What the side column of a record page holds. | [ui framework](ui-framework.md#what-the-model-decides) |
| `panel` | What a side panel shows. | [ui record page](ui-record-page.md#what-a-side-panel-shows) |
| `panel_summary` | Whether a side panel shows the summary strip. | [ui record page](ui-record-page.md#what-a-side-panel-shows) |
| `ledger` | Store the model as a lean ledger table. | [ledger models](../concepts/ledger-models.md) |
| `append_only` | The database refuses updates and deletes. | [ledger](../guides/ledger.md#options) |
| `timestamps` | Ledger models: `None`, `"created"`, `"modified"` or `"both"`. | [ledger](../guides/ledger.md#options) |
| `indexes` | Composite and unique indexes. | [models](models.md#composite-and-unique-indexes) |
| `focus` | The field a new form puts the cursor in. | [ui record page](ui-record-page.md#where-the-cursor-starts) |
| `cards` | Zero to five derived fields or measures shown as cards. | [record layouts](../guides/record-layouts.md#compact-record-page) |
| `duplicate` | Whether More > Duplicate is offered. | [ui record page](ui-record-page.md#duplicate) |
| `image` | The Image field shown as the record picture. | [attachments and images](../guides/attachments-and-images.md#image-fields) |
| `script` | The model script file. | [model scripts](../guides/model-scripts.md) |
| `on_open` | The model script method run when a record opens. | [model scripts](../guides/model-scripts.md#on_open) |
| `abstract` | A base class that is not a model of its own. | [models](models.md#abstract-models) |
| `importable` | Whether people may import CSV into the model. | [import csv](../guides/import-csv.md) |

## Labels, lists and search

```python
from evlet import Currency, Model, Registry, Select, Text

class Asset(Model):
    class Meta:
        label = "Asset"
        plural = "Assets"
        description = "Keep track of equipment."
        list_fields = ("title", "status", "cost")
        search_fields = ("title",)

    title = Text(required=True, max_length=120, placeholder="Equipment name")
    status = Select(["available", "in_use"], default="available")
    cost = Currency(default="0.00", label="Purchase cost")

registry = Registry(Asset)
```

Pass the registry to `Database` and `Application`. Apply an explicit `CreateModel`
migration when adding this model to an existing database, as described in the
[migrations](migrations.md). No frontend model map,
form template, table columns, or navigation entry is required.

The defaults:

| Option | Default |
| --- | --- |
| `label` | Class name split into words |
| `plural` | Label plus `s`, `es` after s, x, z, ch or sh, and `ies` for a y after a consonant (Ledger entries); override irregular plurals |
| `description` | Empty text |
| `title_field` | Visible `name`, `title`, `reference`, first short text field, or `id` |
| `list_fields` | ID plus the first four visible fields excluding LongText |
| `search_fields` | First eight visible short text fields |

Lists and search accept up to eight distinct fields. A title field must be a
visible short text field or `id`. Search fields must be visible text types.
Invalid field references and unknown options fail when constructing the registry.
`id` is always included in the generated list. Changing these options does not
change the stored schema or require a migration.

## Search, filters, ordering and pagination

List controls send requests to the server. They do not filter a downloaded table.
Search matches any configured search field, or an exact ID (with optional `#`).
Search is limited to 200 characters. Text matching uses SQLite's ASCII case
folding and treats SQL wildcard characters literally.

Add filters to combine typed comparisons with AND. Search matches are grouped
with OR and combined with those filters using AND. The renderer provides equality,
null checks, text comparisons, and numeric/date ranges according to field type.
The existing API also supports bounded membership and relationship paths. Sorting
uses a selected field and direction, with the backend's ID tie-breaker.

`GET /api/{model}` now accepts `q` alongside `filters`, `order_by`, `limit`, and
`offset`. Its response adds `total`, the count after search and filters. Records
and count are read from the same SQLite snapshot. Pages contain 20 rows in the
renderer and retain the API's maximum of 100. Next is disabled on the final page,
including when it contains exactly 20 records.

Python callers can use `database.list(..., search="text")`,
`database.count(..., search="text")`, and
`records, total = database.page(Model, limit=20, filters={...}, search="text")`.

