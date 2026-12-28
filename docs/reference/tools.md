# The Tool Engine

One set of tools serves every AI entry point: MCP clients (remote and `evlet mcp`), the API, and
Eva when it arrives. Every tool call runs as the person, through the same routes and permission
checks as the browser, and is checked again each time it runs. A tool listed earlier grants
nothing. Tools never get database, SQL, file system or shell access, and never act as anyone
else. The transaction session that a `@state` hook or an action handler gets
(`self.context.session`) is refused on every context a tool reaches, services and reports
included; a tool that runs an action runs the app's own handler
([The transaction session in hooks and actions](../guides/actions.md#the-transaction-session-in-hooks-and-actions)).

## Tools

`evlet/tools.py` holds one definition per tool: its schema, whether it reads, writes or
destroys, and which confirmation group a change belongs to. MCP tool lists are generated from
it.

| Tool | Kind |
| --- | --- |
| `discover_models`, `describe_model`, `list_records`, `get_record` | Read |
| `aggregate_records` (the measures API), `record_history` (the activity) | Read |
| `list_reports`, `run_report` | Read |
| `list_files`, `read_file` | Read |
| `list_services`, `job_status` | Read |
| `create_record`, `update_record` | Write |
| `change_state` (State moves), `run_action`, `call_service` | Write |
| `delete_record` | Destructive |
| `site_list`, `site_files_list`, `site_file_read` | Read; MCP and Eva, with "Manage sites" |
| `site_files_write`, `site_publish`, `site_rollback` | Write; MCP and Eva, with "Manage sites" |
| `custom_app_list`, `custom_app_status`, `custom_app_files_list`, `custom_app_file_read` | Read; MCP only, the `admin` role |
| `custom_app_create`, `custom_app_fetch`, `custom_app_files_write`, `custom_app_file_delete`, `custom_app_discard`, `custom_app_pull`, `custom_app_apply`, `custom_app_push` | Write; MCP only, the `admin` role |

A tool is listed only when it can apply (an app with reports, actions, documents, files or
Activity), but listing grants nothing: every call is authorized again by the route it uses.
Changes to a saved record read it first and send its revision, so the change, and any
approval, name the same version. `read_file` returns UTF-8 text only (2 MB at most, 60,000
characters); other files report their size.

`change_state` takes `{model, id, rule, remark?, values?}`. `rule` is a rule key from the
record's `_moves` (or the schema's `state.rules`), and the call goes to
`POST /api/{model}/{id}/moves/{rule}`, so the rule's `by`, `when` guard, remark, closed periods
and current state are checked as they are for the browser. `remark` is the note the rule asks
for; `values` fills the fields the move asks for. The tool is listed when some model has a
State with rules the role can see. A move into a final step is in the destructive group; every
other move is in the confirm group.

Business services become tools only when the app marks them. Their docstring is what
assistants read; public endpoints cannot be tools:

```python
@api(method='GET', permission=(Project, 'read'), tool=True)
def project_overview(context, project: RecordId):
    """One project at a glance: its status, progress, budget and how many of its tasks are done."""
```

A parameter annotated `RecordId` takes a record's text id (`"01hc1sd9vc1ye"`) and arrives as a
`RecordId`; the tool schema describes it as a string. Services and actions take `str`, `int`,
`bool`, `float` and `RecordId` arguments.

The Playground offers `playground.project_overview` this way.

### Which AI entry point may use a service

`tool=True` offers a service to Eva and MCP clients alike. An app can keep one of its own services
for one of them:

| `tool=` | Listed and callable for |
| --- | --- |
| `False` (the default) | No AI entry point: not a tool |
| `True` | Eva (chats and scheduled tasks), MCP clients and API keys on `/api/_tools` |
| `'eva'` | Eva only, in chats and in scheduled tasks |
| `'mcp'` | MCP clients only |

```python
@api(method='GET', permission=(Project, 'read'), tool='mcp')
def project_digest(context, limit: int = 50):
    """Every project with its status and progress, for a client that summarises many projects at once."""
```

Use `'eva'` for a service that must go through Eva's confirmation settings and chat rules, and
`'mcp'` for token-heavy work better done by an external client. Any other value raises
`ValueError`, and public endpoints still can't be tools. The built-in tools have no such option.

`list_services` lists only the services offered to the calling origin, and each entry's
`offered_to` says who they are for (`["eva", "mcp"]`, `["eva"]` or `["mcp"]`). `call_service`
refuses a service offered elsewhere with 403 and the reason ("This service is offered to Eva only,
not to MCP clients or API keys."), logged with the outcome `denied`. A person whose role can't call
the service gets the same answer as for one that doesn't exist. The limit is only on which AI
entry point may use the service as a tool: called at its own route, `/api/_services/<name>`, it is
an ordinary service with its usual permission checks. The Playground offers
`playground.project_digest` to MCP clients only.

### Site tools

The instance's sites ([Site tools and Manage sites](../guides/sites.md#site-tools-and-manage-sites)) have six tools, for MCP
clients and Eva only. They are listed only on an instance that can hold sites and only for people
whose role has **Manage sites** ([Manage sites](../guides/controls.md#manage-sites)); every call goes to the
`/api/_sites` routes, which check it again. `site_files_write` takes `{site, files: {path: text}}`
and writes the draft (the create/change group: an MCP client asks its user, Eva follows its
settings). `site_publish` `{site, note?}` and `site_rollback` `{site, release?}` change what the
public sees, so they are in the confirm group and approved in Evlet. `site_file_read`
`{site, path, release?}` returns stored content, so an Eva chat that used it asks before every
change after. The log keeps the file paths a write named, never their content.

### Custom app tools

An instance's own apps ([Custom apps](../guides/custom-apps.md)) have twelve tools, for MCP clients of people with the
built-in `admin` role only. They are listed when the project endpoint runs the instance and the instance allows them
(by default in development; in production with `Instance(custom_apps=True)`; not yet in shared hosting). The instance
passes each call to the project endpoint, which knows the instance by a key it gave that process, so a call reaches
the apps of its own instance and no other. `custom_app_apply` and `custom_app_push` are approved in Evlet; the
approval of an apply holds only for the draft it was given for.

## Approvals

Being allowed to make a change does not always mean making it without a click. These are
confirmations of tool writes (Eva write confirmations, for Eva), not a State's approval
levels. For MCP clients:

| Kind of change | MCP clients |
| --- | --- |
| Read, search, totals, files | Run |
| Create or change a record | Run; the client asks its user |
| Move a document, app actions, business services (POST), publish or roll back a site | Approved in Evlet |
| Delete, a move into a final step | Approved in Evlet |

A business service declared with `method='GET'` reads (its context is read only), so `call_service` runs it
without asking, as it runs the other read tools. The read-only context refuses record writes; a service with any other
effect (files, network, processes, another transaction) must be declared `POST` so that it asks.

The project endpoint's tools ([Approvals](../operations/project-endpoint.md#approvals)) are services with two more
hooks, set by the framework, not by `@api`: one leaves a service out of `list_services` and answers a call with 403
and its reason (the develop tier in production), and one decides per call whether it asks: always (with a warning on
the approval card, such as what a restore loses), never, or as above.

An app action that only opens a prompt (its body is `return SomePrompt` or `return SomePrompt(...)`
with constant arguments, or the action declares `inputs=`) writes nothing, so `run_action` runs it
without asking and returns the prompt. The approval is asked once, on the `answer_prompt` call that
submits it.

The API never asks: a key or session is the person's own program. Formal approvals in apps
always apply as well.

An approval-needing call answers with an error that names the request. The person approves
it in Settings → AI assistants ("Waiting for your approval"), and the client calls the same
tool again with the same arguments. The approval covers that one call with those arguments on
that revision of the record, from that client, once, for 24 hours. If the record changes first, a new approval
is needed. Only a signed-in browser session can answer an approval, never a key or an
assistant. A change the person's role cannot make is refused at once, without asking anyone:
an operation the role lacks, a field it can't write, or a move it can't make from the record's
current state.

Eva has its own settings for this, and one more rule: once an Eva chat has read stored data,
every change asks ([When Eva asks first](../guides/eva.md#when-eva-asks-first)).

Evlet Cloud is the one caller that is not a signed-in person and may answer approvals: a request signed by Cloud
([Signed requests](../operations/server-agent.md#signed-requests)) lists and answers, through `/api/_tools/approvals`,
only the approvals its own calls (origin `cloud`) created, and only after the person in Cloud has confirmed.

## Routes

| Route | Purpose |
| --- | --- |
| `GET /api/_tools` | The tools this session or key may call now, with schemas |
| `POST /api/_tools/execute` | `{"tool", "arguments"}`: 200 with `result`, 202 with `approval`, or the error |
| `GET /api/_tools/approvals`, `POST /api/_tools/approvals/<id>` | A person's approvals, and `{"approve": true or false}`. Sessions only |
| `GET /api/_tools/calls` | A person's own tool calls. Sessions only |
| `GET /api/_controls/tools?origin=&outcome=&tool=&q=&before=` | The Tool log (Controls) |
| `GET /api/_reports` | The reports this person can run, used by `list_reports`. `run_report` adds `view`, the report's browser address ([Reports](../guides/reports.md)) |

A read-only API key may call `POST /api/_tools/execute` and run reports through `run_report`;
its write tools are refused. Called directly, `POST /api/_reports/<name>` still needs a write key.

## The Tool log

`evlet_tool_calls` keeps one row per call for 90 days: when, who, origin (`mcp`, `api`, `eva`,
`schedule`, and `cloud` for a request signed by Evlet Cloud on the server agent or a project endpoint), client, tool, record, read or write, outcome (`ok`, `denied`,
`failed`, `approval`), time, redacted inputs and the error. Inputs keep identifiers as they
are and only the names of the fields sent in values and filters, never their values. It
replaces `evlet_mcp_calls`. The framework migration `0002_tool_calls` moves its rows over and
drops it when `evlet migrate` runs after the upgrade, after the backup
([Upgrade Evlet](../guides/upgrade-evlet.md)). Record changes still go to each
record's activity, and settings changes and approval answers to the audit log.

Oversized redacted inputs are replaced with a small valid JSON summary. Historical truncated
rows show an unavailable-details marker instead of preventing the log from opening. Eva's
conversation-level record-reading marker stays with the chat, so pruning this diagnostic log
cannot remove the approval requirement for later changes influenced by those records.

Controls → AI → Tool log lists it with filters. People see their own requests in Settings.

## Design

One Tool Engine (`evlet.tools`) serves Eva, MCP clients and the API. Each tool is
a call to an existing authenticated route, dispatched in process as the person, so there is no
second permission system and no AI-specific business code. The engine adds argument checks,
approvals bound to the exact call and record revision, and one log of every call.

