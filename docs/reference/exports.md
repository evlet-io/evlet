# Root exports

Every public Python name is exported from `evlet`; import it from there, not from the module
that defines it. This page lists each one with the page that documents it.
`tests/guards/test_public_api.py` pins the list and every signature ([API stability](api-stability.md)).
App test helpers are imported from `evlet.testing` instead ([testing an app](../guides/testing-an-app.md)).

## Models and fields

| Name | What it is | Page |
| --- | --- | --- |
| `Model` | Base class of every model. | [Models and records](models.md) |
| `Child` | Base class of a Table's row model. | [Owned tables](../guides/owned-tables.md) |
| `Table` | A field holding owned child rows. | [Owned tables](../guides/owned-tables.md) |
| `ChildTable` | Child rows in the nested app layout. | [Owned tables](../guides/owned-tables.md) |
| `Registry` | The models of one application. | [Models](../concepts/models.md) |
| `RecordId` | A record id: an int in Python, 13 characters of text in JSON and URLs. | [Models and records](models.md#record-ids) |
| `Text`, `LongText`, `RichText`, `Email`, `URL`, `Phone` | Text fields. | [Fields](fields.md) |
| `Integer`, `Decimal`, `Currency`, `Percent`, `Duration` | Number fields. | [Fields](fields.md) |
| `Boolean`, `Date`, `DateTime`, `Time` | Other scalar fields. | [Fields](fields.md) |
| `Select`, `MultiSelect`, `Tags` | Choice fields. | [Fields](fields.md) |
| `Link`, `AnyLink` | A link to a record of one model, or of any model. | [Fields](fields.md) |
| `Image` | One private image per record. | [Attachments and images](../guides/attachments-and-images.md#image-fields) |
| `Sequence` | A gapless document number field. | [Document numbers](../guides/sequences.md) |
| `Naming`, `Series` | How a record's `name` is assigned. | [Document numbers](../guides/sequences.md#naming-series) |
| `CurrentUser` | `default=CurrentUser` fills in the signed-in user. | [Fields](fields.md) |
| `Ref` | A path to another value, for defaults and filters. | [Search and Link options](../guides/search-and-link-options.md) |
| `Option` | What a record shows as a Link option. | [Search and Link options](../guides/search-and-link-options.md#what-each-option-shows) |
| `Query` | A typed, permission-aware source for derived fields. | [Derived values](../guides/derived-values.md) |
| `depends` | Declares what a derived value reads. | [Derived values](../guides/derived-values.md) |
| `Extend` | Additions one app makes to another app's model. | [Model scripts](../guides/model-scripts.md#extending-a-model-from-another-app) |
| `Js` | A value a model script works out in the browser. | [Model scripts](../guides/model-scripts.md) |

## Errors

| Name | Raised when | Page |
| --- | --- | --- |
| `ValidationError` | A value or record fails validation (HTTP 422). | [Models and records](models.md) |
| `ConflictError` | A uniqueness, foreign-key or append-only conflict (HTTP 409). | [Models and records](models.md) |
| `NotFoundError` | A record does not exist (HTTP 404). | [Models and records](models.md) |
| `SchemaError` | The database schema does not match the models. | [Migrations](migrations.md) |
| `LockTimeout` | `tx.lock()` waited longer than its timeout. | [Write to a ledger](../guides/ledger.md) |
| `StorageError` | Private file storage failed. | [Tenants on one server](../operations/tenancy.md) |

## Documents, states and actions

| Name | What it is | Page |
| --- | --- | --- |
| `State` | A document's steps and moves (`State.Step`, `State.Move`, `State.Remark`). | [States and moves](../guides/states-and-moves.md) |
| `validate`, `state`, `release` | Hooks: on save, on entering or leaving a state, on the released set. | [Hooks and releases](../guides/hooks-and-releases.md) |
| `action` | A model method shown as a button, with validated inputs. | [Model actions](../guides/actions.md) |
| `Prompt`, `Outcome` | The form an action opens, and what it answers. | [Prompts](../guides/prompts.md) |
| `Activity` | `Meta.activity`: a record's history. | [Activity](../guides/activity.md) |

## Layout, reports and measures

| Name | What it is | Page |
| --- | --- | --- |
| `Section`, `Main`, `TableSection`, `Html` | Parts of a record layout. | [Record layouts](../guides/record-layouts.md) |
| `Related`, `Attachments` | Related records and private files of a model. | [Model meaning](../concepts/model-meaning.md) |
| `Chart` | A chart in a report or a record layout. | [Reports](../guides/reports.md) |
| `Report`, `Column` | A report and its columns. | [Reports](../guides/reports.md) |
| `Count`, `CountDistinct`, `Sum`, `Min`, `Max` | Aggregate measures. | [Measures](../guides/measures.md) |
| `Day`, `Month`, `Year` | Date grains for grouping measures. | [Measures](../guides/measures.md) |
| `PrintDesign` | A print design for PDF output. | [Print designs](../guides/printing.md) |
| `Workspace`, `NavSection`, `NavGroup`, `Shortcut` | The sidebar's workspaces. | [Workspaces](../guides/workspaces.md) |

## Permissions and sign-in

| Name | What it is | Page |
| --- | --- | --- |
| `Policy`, `Rule` | Role permissions on models, fields and rows. | [Permissions](../concepts/permissions.md) |
| `any_of`, `own_customer`, `Hierarchy`, `SCOPES` | Row scopes. | [Permissions](../concepts/permissions.md#team-and-hierarchy-scopes) |
| `trusted` | Run app code a request calls as trusted Python. | [Reports](../guides/reports.md#trusted-reads) |
| `periods` | Read and set period locks from trusted code. | [Closed periods](../guides/closed-periods.md) |
| `LocalAuth`, `User` | Local accounts and the signed-in user. | [Accounts and sessions](../concepts/accounts-and-sessions.md) |
| `Security` | An instance's sign-in rules in `config.py`. | [Instance configuration](instance-config.md) |
| `OIDC` | Optional company sign-in. | [Company sign-in (OIDC)](../guides/oidc-sign-in.md) |
| `DevSignIn` | One-time development sign-in links. | [CLI](cli.md#development-sign-in-links) |

## Migrations

| Name | What it is | Page |
| --- | --- | --- |
| `Migration`, `MigrationPlan` | A migration, and what `migrate()` would do. | [Migrations](migrations.md) |
| `CreateModel`, `AddField`, `AddTable`, `AlterField`, `RenameField` | Schema operations. | [Migrations](migrations.md) |
| `RetireField`, `DropField` | Retire or drop a field. | [Migrations](migrations.md#retiring-and-dropping-fields) |
| `DeleteModel` | Delete a removed model with its rows and framework data. | [Migrations](migrations.md#deleting-a-model) |
| `AddIndex`, `DropIndex`, `SetAppendOnly` | Index and append-only operations. | [Migrations](migrations.md) |
| `RunData`, `Recompute` | Data steps. | [Migrations](migrations.md#data-steps) |

## Applications, instances and routing

| Name | What it is | Page |
| --- | --- | --- |
| `Application`, `DevApp`, `Database` | The ASGI application, a local shortcut, and the database. | [Projects, apps and instances](../concepts/projects-apps-instances.md) |
| `AppDefinition` | Registration of a nested app. | [The app layout](app-layout.md#older-nested-apps) |
| `Instance` | An instance's settings in `config.py`. | [Instance configuration](instance-config.md) |
| `Tenant`, `TenantRegistry`, `TenantApplication` | Several customers on one server. | [Tenants on one server](../operations/tenancy.md) |
| `Frontend`, `Docs`, `ControlsAccess` | Browser entry points and the built-in ones. | [Frontends and routing](../concepts/routing.md) |
| `Host`, `ApiScope` | Sub-hosts and what a frontend may call from one. | [Hosts, realms and portals](../guides/hosts-and-realms.md) |
| `Request`, `Response` | What a server frontend's handler gets and returns. | [Frontends and routing](../concepts/routing.md#frontends) |
| `api`, `cron` | Service functions: an HTTP endpoint, a schedule. | [The app layout](app-layout.md) |
| `AppSettings`, `UserPreferences` | App settings and per-person preferences. | [Settings](../guides/settings.md) |

## Jobs, events and storage

| Name | What it is | Page |
| --- | --- | --- |
| `JobQueue`, `Task`, `Schedule` | The job queue, a task and a schedule. | [Background jobs](../guides/jobs.md) |
| `JobContext`, `JobReceipt` | What a task handler gets, and what enqueue returns. | [Background jobs](../guides/jobs.md) |
| `EventStore` | Record events for live updates. | [Live updates](../guides/live-updates.md) |
| `SQLiteStorage`, `LocalFileStorage` | Private file storage in SQLite or local files. | [Tenants on one server](../operations/tenancy.md) |
| `S3Storage`, `LambdaHTTP` | S3-compatible storage and the Lambda HTTP adapter. | [S3 and Lambda](../operations/s3-and-lambda.md) |

## Connectors, AI and money

| Name | What it is | Page |
| --- | --- | --- |
| `Connector`, `ConnectorField`, `ConnectionFailed` | Connections to other services, set up in Controls. | [Connectors and mailboxes](../guides/connectors-and-mailboxes.md) |
| `Mail` | `Meta.mail`: the Email fields a mailbox matches. | [Connectors and mailboxes](../guides/connectors-and-mailboxes.md) |
| `HTTPClient`, `MCPServer`, `ConnectorError` | The local MCP connector. | [Connect an MCP client](../guides/mcp-clients.md) |
| `AI` | `config.py`'s AI settings, which Eva needs. | [Eva](../guides/eva.md) |
| `currency_decimals`, `currency_unit`, `round_money` | Decimal places and rounding per currency. | [Currencies](../guides/currencies.md) |
| `set_currency_decimals`, `round_stored_money`, `set_currency_display` | Change currency decimals and display. | [Currencies](../guides/currencies.md) |
