# Permissions

Permissions are checked on the server for every HTTP surface: lists, details, writes, actions,
attachments, Eva, tools and MCP. Python sessions, hooks and action handlers are trusted code
and do not apply them.

## Rules on the model

A flat app's models deny every role they do not name. Besides `admin`, `editor` and `viewer`, a model may
name `portal`, `public` and any role the app declares in `roles.py`; a custom role a model leaves out gets its base
role's rule. The starter declares its rules on the class:

```python
from evlet import Model, Rule, Text

class NotesItem(Model):
    permissions = {
        'admin': Rule(('read', 'create', 'update', 'delete')),
        'editor': Rule(('read', 'create', 'update')),
        'viewer': Rule(('read',)),
    }
    title = Text(required=True, max_length=160)
```

Leave a role out and it cannot see the model at all. Rules can also restrict fields and rows,
as below. Owned child rows follow their document's rules unless they declare their own.
Nested apps (`evlet app NAME --legacy`) keep the role defaults of `Policy` instead of default
denial.

## Rules in Python

An application built in Python takes a `Policy`. `Policy(registry)` grants Admin and Editor
read/create/update/delete, and Viewer read access. Override a role/model pair with an
explicit `Rule`:

```python
from evlet import Policy, Rule

policy = Policy(registry, rules={
    ('editor', Customer): Rule(
        operations=('read', 'create', 'update'),
        read_fields=('customer_name', 'email', 'active'),
        write_fields=('customer_name', 'email'),
        scope=lambda user: {'active': True},
    ),
    ('viewer', Payment): Rule(operations=()),
})
app = Application(database, auth=auth, policy=policy)
```

A scope returns the same bounded typed filter object as an ordinary query, or one of
the team forms below. It is
combined with client filters using AND in SQL, before pagination and counting.
The same scope checks record reads, writes, actions, attachments, and referenced
Link values. A Link or Reference to a record outside the scope shows as empty on every
read: lists, details, draft previews and calculated values. A query field that reads
a child table, a Link lookup or a `Query` source with a scope for this role is not shown
to the role at all, because it was built from rows the role cannot see. Evlet cannot tell what `derive()` read, so
leave such derived fields out of the role's `read_fields` yourself ([Permissions of derived values](calculations.md#permissions)). Creates and updates that leave the allowed scope roll back. Write
permissions require read access. Omitted field sets mean all fields; empty tuples
mean no fields. `read_only` fields also reject HTTP writes.

Before any Rule, one framework rule decides what a model allows at all, so no Rule or
Controls override can widen it. While a request is served, a model with
`Meta.api = "read"` takes no write of any kind and a model with `Meta.api = None` takes nothing
([How much of a model callers reach](../reference/http-api.md#how-much-of-a-model-callers-reach)). The app code the request
runs (actions, moves, reactions, prompts, services, jobs) is trusted and writes as usual, so a
posting action can be the only way into a ledger. A period lock (`Meta.period`) applies to
every writer, trusted code included ([Closed periods](../guides/closed-periods.md)).

## Team and hierarchy scopes

A filter object combines its filters with AND. Two scope forms cover "own records or the
team's" rules, such as employees, managers and HR on leave and payslips:

```python
from evlet import Boolean, Hierarchy, Link, Model, Rule, any_of

TEAM = Hierarchy('people.Employee', parent='reports_to')

class Employee(Model):
    permissions = {'viewer': Rule(('read',), scope=TEAM.team())}
    reports_to = Link('people.Employee', index=True)

class Leave(Model):
    permissions = {'viewer': Rule(('read', 'update'),
                                  scope=any_of(TEAM.team('employee'), {'public': True}))}
    employee = Link(Employee, index=True)
    public = Boolean(default=False)
```

- `Hierarchy(model, parent=...)` declares a tree of records of one model through a Link to
  the same model. `team(field='id', include_self=True)` is a row scope: rows whose `field`
  names the user's linked record of that model (`LocalAuth.link_user`), or any record below
  it at any depth. `field` is `id` on the hierarchy model or a Link (or Link path, such as
  `employee__reports_to`) to it. `include_self=False` keeps only the records below, such as a
  manager's reports' payslips without their own. A user with no linked record sees no rows.
- `any_of(*scopes)` allows a row when any of its scopes or filter objects allows it. An empty
  filter object among them allows every row.

The team is resolved inside one SQL statement with a recursive query (`WITH RECURSIVE`),
so it has no size limit and needs no Python lookups. The values bound
are the user's linked record IDs only. `UNION` stops at a cycle in the data. Policies check
each declared team when they are built: the parent must be a Link to the same model, and the
field must lead to it. Declare the parent Link with `index=True` so each level is an index
lookup; see [Team row scopes](../operations/performance.md#team-row-scopes) for plans and measurements.

These scopes apply wherever a filter-object scope does: lists, counts, search, detail, writes,
actions, attachments, related records, measures and aggregates, activity reads, realtime
events, Link values in responses, the Link filter guard, and filter lists with child table
groups (`EXISTS`) on list, aggregate and measures routes. HR roles without a scope see
every row. Controls offers an app-registered team or `any_of` scope for every model it compiles
for. The Playground's Employees show a manager, a team member and an outsider
(`examples/playground/team.py`).

A link decides what a team scope shows, so `LocalAuth.link_user` and `unlink_user` write each
change to the Controls audit log (area Users, with an `actor` argument; `evlet link-user` records
`cli`). A move in the tree is an ordinary edit of the parent Link: declare the hierarchy model with
`Meta.activity = Activity(tamper_evident=True)` to keep who moved whom and when, as the
Playground's Employee does.

Operations may also name `print` (printing with a print design; admin has it by default, see
[Permission](../guides/printing.md#permission)). Moves need no operation of their own: a State rule's
`by` and update permission decide them ([States and moves](../guides/states-and-moves.md)).

Restricted fields are removed from responses, search, and schema metadata. Querying
or sorting on unavailable fields is rejected. Link IDs are returned as null when
the target record is outside the user's scope. Cross-model filter/order paths are
rejected by the authenticated API because they could expose another model's rows
or fields. Python queries retain relationship traversal. For a row-scoped Link target,
direct `eq` and `in` filters are permitted only when every referenced target is readable
by the caller. Other operators are refused, and inaccessible references use the same
generic query-field denial. Arbitrary permission-aware relationship traversal remains
outside the authenticated HTTP query contract.

Child table filters (`{"child": "prices", ...}`, see [Filter lists and child tables](../reference/queries.md#filter-lists-and-child-tables))
follow the same rules on the child rows: the role must be able to read the child model, every
field named in the group must be readable on it, and a child model with a row scope of its own
cannot be queried. An unknown field, a field the role cannot read, an unknown table and a table
the role cannot read all give the same 403 "Query field is unavailable", before any value is
compared. A restricted field is refused, never answered, so filters cannot be used to guess its
values. The parent's row scope, tenant and account checks apply as for any list.

