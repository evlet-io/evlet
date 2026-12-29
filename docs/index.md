# Evlet documentation

Every page of the documentation, grouped by purpose. `evlet docs` serves the same pages offline
(all but Contributors). [llms.txt](llms.txt) lists them for language models.

## Start

Install Evlet and build a first site, step by step.

- [Install Evlet](start/install.md): Python environment, optional extras, the Playground and offline docs.
- [Your first site](start/first-site.md): Create a project, an app and an instance, and sign in.
- [Change and test your app](start/first-app.md): Edit a model with live reload, migrate, and run the app tests.
- [Next steps](start/next-steps.md): A second site on the same app, and where to read next.

## Concepts

How Evlet is put together. Read these before the guides.

- [Projects, apps and instances](concepts/projects-apps-instances.md): Code in apps, data in instances, and the Python objects behind them.
- [Agent, project and instance](concepts/levels.md): The three levels, what each runs and owns, and what they share.
- [Models](concepts/models.md): A model class defines the table, validation, API and screens.
- [Documents and states](concepts/documents-and-states.md): State fields, locks and the confirm, reopen and cancel pattern.
- [Calculations](concepts/calculations.md): Defaults, copies, derived values and queries, and the order of a save.
- [Accounts and sessions](concepts/accounts-and-sessions.md): Local accounts, roles, sessions, cookies and request checks.
- [Permissions](concepts/permissions.md): Role rules on models, fields and rows, and team scopes.
- [The generated UI](concepts/generated-ui.md): What the browser interface renders from the schema.
- [Frontends and routing](concepts/routing.md): Frontends, reserved paths, route resolution and `evlet routes`.
- [Model meaning](concepts/model-meaning.md): Key fields, cards, status, related records and attachments.
- [Ledger models](concepts/ledger-models.md): Lean, high-volume tables that trusted Python writes.

## Guides

One task per page.

- [What you can customize](guides/customize-an-app.md): A walk through models, lists, actions, permissions and migrations.
- [Record layouts](guides/record-layouts.md): Sections, `Main` blocks, compact record pages and focus.
- [Lists](guides/lists.md): List tabs, list cards and filters.
- [Workspaces](guides/workspaces.md): The sidebar: workspaces, sections, shortcuts, badges and icons.
- [States and moves](guides/states-and-moves.md): Declare a `State`, approvals, how it shows, moves and locks.
- [Hooks and releases](guides/hooks-and-releases.md): `@validate`, `@state`, `@release`, versions and restore.
- [Model actions](guides/actions.md): `@action` buttons, their inputs and the transaction session.
- [Prompts and bound records](guides/prompts.md): The form an action opens, and records as objects in Python.
- [Derived values](guides/derived-values.md): Totals and other values a document works out in `derive()`.
- [Validation](guides/validation.md): Field options and `@validate` checks, and rules that depend on other values.
- [Owned tables](guides/owned-tables.md): Child rows in one transaction, row changes and large tables.
- [Section rows](guides/section-rows.md): Headings that group the rows of a Table.
- [Document numbers](guides/sequences.md): `Sequence` fields, counters and naming series.
- [Measures and the aggregate API](guides/measures.md): Exact aggregates in Python, declared measures and their routes.
- [Reports](guides/reports.md): Filters, typed rows, totals, charts, export, print and Eva.
- [Print designs](guides/printing.md): PDF designs for records: regions, blocks and templates.
- [Activity](guides/activity.md): A record's append-only history, notes, mentions and hash chain.
- [Write to a ledger](guides/ledger.md): Ledger writes, reserved ids and transaction locks.
- [Closed periods](guides/closed-periods.md): Lock dates that refuse writes to past periods.
- [Currencies](guides/currencies.md): Where a field gets its currency, decimals and display.
- [Attachments and images](guides/attachments-and-images.md): Private files, images in rich text and Image fields.
- [Search and Link options](guides/search-and-link-options.md): Search fields, Link filters and what an option shows.
- [Import CSV and remembered values](guides/import-csv.md): CSV import into a model and values a form remembers.
- [Extend a model from another app](guides/extend-a-model.md): Checks one app adds to another app's model.
- [Background jobs](guides/jobs.md): Queue jobs, schedules, progress and the worker.
- [Custom pages](guides/custom-pages.md): Write a page yourself, in any framework or none, over the browser client.
- [Live updates](guides/live-updates.md): Record events over SSE and polling.
- [Custom apps](guides/custom-apps.md): Apps of one instance, made or installed through its MCP, with their own repository.
- [Instance sites](guides/sites.md): Public websites an instance publishes, with collections and templates.
- [Hosts, realms and portals](guides/hosts-and-realms.md): Sub-hosts, portal users, public endpoints and `routes.py`.
- [Controls](guides/controls.md): The admin page: access, roles, MCP and AI, and the audit log.
- [Change models in Controls](guides/controls-models.md): Overrides of models, naming, apps, routing and settings.
- [Connectors and mailboxes](guides/connectors-and-mailboxes.md): Connections to other services, email and personal mailboxes.
- [API keys](guides/api-keys.md): Keys for scripts and services that call the API.
- [Settings](guides/settings.md): Personal settings pages and app settings.
- [Two-step sign-in](guides/two-step-sign-in.md): Authenticator codes, backup codes and the secret key.
- [Company sign-in (OIDC)](guides/oidc-sign-in.md): Sign in through a company identity provider.
- [Eva](guides/eva.md): The built-in AI assistant: turning it on, approvals and allowances.
- [Connect an MCP client](guides/mcp-clients.md): Local and remote MCP, discovery and OAuth.
- [Testing an app](guides/testing-an-app.md): `evlet.testing`: a temporary instance and an HTTP client.
- [Upgrade or retire an app](guides/upgrade-an-app.md): Change app code safely, seed data, retire an app, move a project.
- [Upgrade Evlet](guides/upgrade-evlet.md): Framework migrations and the upgrade steps for an instance.

## Reference

Exact names, options, commands and routes.

- [Root exports](reference/exports.md): Every name `evlet` exports, with the page that documents it.
- [API stability](reference/api-stability.md): The version plan, the public surface and how it changes.
- [Fields](reference/fields.md): Field types, their keywords, controls and help text.
- [Model Meta options](reference/model-meta.md): Every `Meta` option, and list and search settings.
- [Models and records](reference/models.md): Abstract models, indexes, ids, names, titles and record times.
- [Queries](reference/queries.md): Typed filters, child table filters and long `in` lists.
- [Conditions](reference/conditions.md): What `when=`, `available_when=` and `where=` can say.
- [Migrations](reference/migrations.md): Migration operations, planning, data steps and recalculation.
- [HTTP API](reference/http-api.md): Record routes, how much of a model callers reach, retries and limits.
- [CLI](reference/cli.md): Every `evlet` command, sign-in links, app packages and Git.
- [Instance configuration](reference/instance-config.md): `config.py`: `Instance`, `Security` and isolation.
- [The app layout](reference/app-layout.md): The folders of an app and what Evlet discovers in them.
- [The Tool Engine](reference/tools.md): Tools for Eva, MCP and the API, approvals and the tool log.
- [The record page](reference/ui-record-page.md): Cursor, title row, duplicate, side panel and unsaved changes.
- [Shell, search and shortcuts](reference/ui-shell.md): Top bar, Explorer, breadcrumb, keyboard shortcuts and install.
- [UI routes and build](reference/ui-routes.md): Browser routes and how the interface is built and served.
- [UI framework](reference/ui-framework.md): Evlet's own browser framework: reactive core, router and screens.
- [UI components](reference/ui-components.md): The component library the screens are built from.
- [Known limits](reference/limits.md): What Evlet does not do today.

## Operations

Run Evlet on a server.

- [Serve a site on a domain](operations/deploy.md): One command for systemd and Caddy, restarts and websites.
- [Serve an instance behind Caddy](operations/caddy.md): The Caddy setup step by step.
- [Several instances behind a proxy](operations/proxy.md): `evlet proxy` for Caddy and nginx, and client addresses.
- [Upgrade Evlet on a server](operations/upgrade-a-server.md): `evlet upgrade`, rollback and restarts.
- [Backups and recovery](operations/backups.md): Back up, restore, interrupted installs and key rotation.
- [Export and import a project](operations/export.md): A project or one instance as one zip, own apps only.
- [Archives](operations/archives.md): Archive and restore a project or an instance; trash, the only permanent delete.
- [Production checklist](operations/production.md): Service account, secrets, database choices and monitoring.
- [The project endpoint](operations/project-endpoint.md): One process for all instances, with a portal and a project MCP.
- [The server agent](operations/server-agent.md): One agent per server runs every project's endpoint, with its own owner, API and MCP.
- [Tenants on one server](operations/tenancy.md): A tenant catalog, hostname routing and private files.
- [S3 storage and AWS Lambda](operations/s3-and-lambda.md): Optional S3-compatible attachments and the Lambda adapter.
- [Performance and limits](operations/performance.md): Hardening, measurement limits and the SQLite capacity plan.
- [Database adapters](operations/database-adapters.md): The query builder boundary and how another database is added.

## Contributors

Working on Evlet itself. Not served by `evlet docs`.

- [Contributing](internal/contributing.md): Source checkout, the Playground, tests, builds and releases.
- [Testing Evlet](internal/testing.md): How the framework's test suite is laid out and kept fast.
- [Architecture](internal/architecture.md): Data flow, dependencies, design and owner decisions.
- [Package layers](internal/package-layers.md): The eight module layers and the import rule.
- [Specification](internal/specification.md): The original framework vision and specification.
- [Benchmarks](internal/benchmarks.md): How to reproduce the measurements, and local results.
- [Record identity](internal/record-identity.md): Design note: id, name and title.
- [Rich text](internal/rich-text.md): Design note: the editor and the stored HTML subset.
- [Unsaved changes](internal/unsaved-changes.md): Design note: keeping edits on leave without writing the record.
- [Declarative application amendment](internal/amendment-v2.md): Design note: the decisions behind the flat app layout.
- [Calendar engine](internal/calendar.md): Design for a calendar engine; not built yet.
- [testCRM](internal/testcrm.md): The model-only CRM that tests the engine and the UI.
- [UI design](internal/ui-design/design.md): The approved design of the browser interface.
- [UI design changelog](internal/ui-design/reference/changelog.md): Approved changes to the reference mockup.
