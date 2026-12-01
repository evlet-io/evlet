# Background jobs

Evlet has a durable job queue in SQLite, with interval schedules, progress and resumable steps.
The queue uses the application's own database and the standard library; no Redis or separate
broker is needed. A worker process runs the jobs. Record-change events are in
[live updates](live-updates.md).

## Try a background task

Start the ordinary Playground with `bash scripts/playground.sh`. The launcher now
starts the API, frontend, and a separate optional job worker. Open a Project, add
some completed and incomplete tasks, and choose **Recalculate progress**. The
action returns immediately with a queued job. The worker updates the percentage
from the saved tasks, and the page shows the job result without a page reload.
A project with no tasks gets zero progress.

`EVLET_RUN_JOBS=0 bash scripts/playground.sh` starts without the worker. Queued jobs
remain in SQLite until a worker starts. Control-C stops only the processes owned
by that launcher. An already-running backend must be restarted to load new code.
The queue needs no app migration: its tables, with event and storage metadata, are created
at initialization.

### Background Playground

A second, smaller Playground shows a job that people start from an action and the application
carries out through system moves. It uses its own database under
`examples/playground/background/.data/`:

```bash
.venv/bin/python -m uvicorn examples.playground.background.app:create_app --factory --host 127.0.0.1
.venv/bin/python -m examples.playground.background.app   # the job worker, in a second terminal
```

Create a price list and choose **Build**. The action queues `build_price_list` with
`self.context.enqueue(...)`. The job acts as the system through
`job.business(tx, system="Price list builder", role="admin")`, makes the system moves Start and
Finish, and reports progress in five resumable steps. The record never offers Start, Finish or
Fail as buttons, and posting to `/moves/building` by hand answers 403. Its History says the moves
were made by the system via Price list builder. Reopen is an ordinary move people make.

For a manually started API, run the worker separately with the same database
configuration:

```bash
.venv/bin/python -m examples.playground.worker
```

For tenants, set `EVLET_TENANT_ROOT` to the same catalog directory used by the API.
Each pass checks enabled tenants and uses their own databases, task registries,
accounts, and event stores. `--once` performs one scheduling and claim pass per
enabled tenant, then exits. It does not drain the entire queue. A disabled tenant
receives no new executions. A task already admitted may finish.

## Queue API and transaction boundaries

Register trusted handlers explicitly. There is no endpoint that accepts an
arbitrary Python function, module name, task payload, or schedule from a browser.
Actions remain the authorized entry point.

```python
from evlet import Application, EventStore, JobQueue, Task

# database, auth, policy, and Project belong to this application.
def recalculate(tx, context, payload):
    project = tx.get(Project, payload['project_id'])
    tx.update(Project, project.id, progress=100)

events = EventStore(database)
jobs = JobQueue(database, [Task('recalculate', recalculate)],
                tenant='acme', events=events, policy=policy)
app = Application(database, auth=auth, policy=policy, jobs=jobs, events=events)
app.initialize()

with database.transaction() as tx:
    receipt = jobs.enqueue(tx, 'recalculate', {'project_id': project_id},
                           user=user, target=(Project, project_id),
                           key='recalculate-request-123')

jobs.run_one()
```

The example handler is intentionally small; the Playground calculates its actual
child-task percentage. `enqueue` participates in the caller's transaction. A
rollback also removes the pending job. A registered `Action` may return the
`JobReceipt`; its HTTP response is 202 with `job` and the current `record`.
`GET /api/_jobs/<id>` returns status for the requesting account or an administrator,
subject to current read access to the target record. Payloads and exception
messages are never returned by this route.

Payloads must be JSON objects up to 16 KiB. `run_at` is an optional nonnegative UTC
Unix timestamp in whole seconds. An optional `key` of 1 to 200 characters prevents
repeated enqueue within that database. Reusing a key with another task, payload,
actor, or target fails. A completed job keeps its key. JSON key order is significant
for this comparison, so reuse the same payload representation when retrying a
request.

A claim commits a random lease token and attempt number before execution. The
handler then runs inside one SQLite write transaction. Its database writes,
success status, and target event commit together. Crashes release that transaction;
another worker can reclaim the job after its lease expires. A stale worker cannot
execute or finish a reclaimed token. `Task` defaults to 3 attempts and a 30-second
retry delay. Retry delay doubles per attempt, capped at one day. Permission,
validation, and missing-record failures are terminal. Other handler exceptions
retry until attempts are exhausted. Public status stores the exception class only;
private process logs contain the traceback.

For user-initiated jobs, execution reloads the account's current active state and
role and checks current update access to the target. `context.user` contains that
fresh user. The handler must check permissions for additional records or operations
it accesses. `user=None` creates a trusted system job. Trusted Python code remains
outside HTTP permission enforcement. To run moves, actions and document writes with their
checks, use the job's [business context](#a-jobs-business-context).

## Queue a job from an action

An `@action` (or a `@state` hook, or any trusted code with a document context) queues a
registered task with `context.enqueue(task, payload, *, key=None, target=None, run_at=None)`:

```python
class PriceList(Model):
    @action("Build", available_when=(F("docstate") == "draft") & (F("requested") == False))
    def build(self):
        self.requested = True
        return self.context.enqueue("build_price_list", {"price_list": str(self.id)})
```

* The job is written in the action's own transaction. It is queued only if the action commits;
  if the action fails, or trusted code rolls the transaction back, there is no job.
* Once the transaction commits, the worker in the same process (`evlet serve`) is woken and
  claims the job at once instead of at its next half-second pass. A worker in another process
  still finds it on its next pass. Nothing else changes: no Redis, no extra worker.
* The job runs as the context's user, read again when it starts, with any API key or AI
  assistant narrowing it was queued under. A context acting as the system queues it with that
  context's role, which must then be admin, editor or viewer. `target=(Model, id)` needs update access now and when the job runs.
* An action that returns the receipt adds `_job` (`{"id", "state"}`) to its detail. It is not
  part of the ETag. `GET /api/_jobs/<id>` follows it.
* `key=` deduplicates as with `JobQueue.enqueue`. The context must not be read only.
* `run_at=` (UTC seconds) delays the job: it stays queued until then.

`JobQueue.wake()` and `JobQueue.wait(timeout)` are the signal underneath, for app workers that
run their own loop: `wait` returns True when a committed transaction queued a job since the last
wait. The Background Playground's worker uses them.

## A job's business context

A handler gets the job's transaction (`tx`) as a trusted `Session`. Writes through it skip
permissions, rules and the Activity. To run moves, actions and document writes with every check
they have over HTTP, ask the job for a document context in that same transaction:

```python
def build_price_list(tx, job, payload):
    context = job.business(tx, system="Price list builder", role="admin")
    context.move(PriceList, payload["price_list"], "building")
```

`job.business(tx, *, user=None, system=None, role=None)` returns an `evlet.documents.Context`.
Who it acts as is always explicit:

| Call | Acts as | Permissions | Recorded as |
| --- | --- | --- | --- |
| `job.business(tx)` | The account that queued the job, read again when the job started, with its API key or assistant narrowing. A job queued with a system role acts with that role. | That account's role, row scopes and field permissions | That account |
| `job.business(tx, user=7)` | Account 7 (an id or a `User`), read again now. It must be active; its current role applies. | That account's role, row scopes and field permissions | That account |
| `job.business(tx, system="Price list builder", role="admin")` | The system, under that name (1 to 60 characters) | The named role's rules. A row scope that names the account matches nothing. | No account (`engine`), with `via: "Price list builder"` in the Activity and the name in Controls audit rows |

* There is no silent bypass. A job queued without a user must pass `user=` or `system=` with
  `role=`; `role` must be one of the application's roles; `user=` and `system=` together are
  refused. An inactive account fails the job with `AccessError` (no retry).
* Job handlers are trusted code, so the context may make
  [system moves](states-and-moves.md#system-moves). Every other check stays: update permission
  and row scope, guards, hooks, calculations, rules, validation, closed periods and
  locks. A `@state` hook still gets `self.context.session`.
* The context shares the job's transaction. Its writes commit with the job, or with the step of
  a resumable task, and roll back with it. The context is only valid inside the handler.
* An external task has no transaction, so it has no business context. Split it into a step
  that writes and a step that calls out, or open a transaction yourself.

Handlers must be short and bounded. They hold the tenant database's SQLite write
lock for their whole execution. Split long work into a resumable task
([below](#progress-and-long-jobs)), whose steps each hold it briefly. Do not use this queue for long network calls,
large exports, or distributed execution. Separate worker processes claim jobs
safely (no job runs twice), but their writes wait outside the API's fair write queue, so prefer
running jobs in the API process (`evlet serve NAME --jobs`, `TenantApplication(jobs=True)`). A default
claim lease is 300 seconds; no heartbeat, cancellation, priority, or dead-letter
service is included. Completed job history is retained; plan retention before
high-volume use.

External effects are at least once, not exactly once. Use
`context.idempotency_key` with an external system that supports deduplication. It
is stable across retries and includes a random database namespace. SQL rollback
cannot undo an email, HTTP request, or other external effect. Restoring a backup
also restores pending jobs and schedules, so review those before restarting workers.

## Progress and long jobs

A handler reports how far it is with `context.progress(done, total=None, message='')`. `done`
is a nonnegative integer, `total` an integer no smaller than `done` or `None` when it is not
known, and `message` at most 200 characters. Progress is written with the handler's own
writes, so it is only seen once that transaction commits. In an `external=True` task, which
holds no transaction, each call is saved at once in a short transaction of its own.

A plain task commits once, at the end, so its progress only shows when it is done. A long
rebuild or recalculation should be a resumable task instead. It runs in steps, each in its
own transaction:

```python
from evlet import Task

BATCH = 200

def rebuild_balances(tx, context, payload):
    # Account and Balance belong to this application; context.checkpoint is None on the first step.
    accounts = tx.list(Account, filters={'id__gt': context.checkpoint} if context.checkpoint else None,
                       order_by='id', limit=BATCH)
    for account in accounts:
        tx.lock(('balance', account.id))
        ...  # Recompute this account's balance from its ledger rows.
    done = tx.count(Account, filters={'id__lte': accounts[-1].id}) if accounts else tx.count(Account)
    context.progress(done, tx.count(Account), f'Up to account {accounts[-1].id}' if accounts else '')
    return str(accounts[-1].id) if len(accounts) == BATCH else None

jobs = JobQueue(database, [Task('rebuild_balances', rebuild_balances, resumable=True)], tenant='acme')
```

The handler is called again and again until it returns `None`. Any other return value is the
checkpoint: JSON of at most 16 KiB, committed with that step's writes and progress, and given
to the next step as `context.checkpoint`. Each step is short, so it holds the database write
lock only briefly and other requests run between steps. On SQLite, writers in one process take
turns: a job step waits behind requests that came first, but never more than about a quarter of a
second, and after each step the job gives up its turn and joins the back of the line. While people
are writing, the job rests after each step for as long as the step took, so it gets about half of the
database's time and runs at full speed again when they stop. So a request
waits at most about one step, and a step that holds the database longer than a second logs a
warning naming the job ([Busy writing on SQLite](../operations/performance.md#busy-writing-on-sqlite)). Every step reloads the job, checks the
lease and rechecks the account and the target record, like the first one. Each committed step
also extends the claim's lease to at least 300 seconds from that step.

A job that stops resumes from its last committed checkpoint:

- **The worker is stopped**, for example with Control-C or because the tenant was disabled.
  Between two steps the worker sees it, puts the job back in the queue without counting an
  attempt, and the next worker carries on from the checkpoint.
- **A step fails.** Only that step rolls back, its progress included. The job is retried by the
  normal rules, and the retry starts from the last committed checkpoint. A manual retry of a
  failed job does too.
- **The process dies.** The step in progress rolls back. Once the lease runs out, another worker
  reclaims the job (counting an attempt) and resumes from the checkpoint.

A step must therefore be safe to run again from the same checkpoint: it should recompute
what it writes, as a rebuild does, rather than add to it. When the job succeeds the checkpoint
is cleared, and the final progress stays. A resumable task cannot be `external`.

`GET /api/_jobs/<id>` returns `progress` as `{"done", "total", "message"}`, or `null` before the
job reports any. The checkpoint is never returned. Controls > Jobs shows progress under each
run's status, with a bar when the total is known, and reads the list again every three seconds
while a run is running. `evlet jobs list --instance NAME` prints the newest jobs with their state,
attempts and progress ([CLI](../reference/cli.md)).

The Playground's **Rebuild all points balances** action on a customer queues `rebuild_points`,
which recomputes every customer's balance from the points ledger 20 customers per step
([Write to a ledger](ledger.md)).

## Follow-up runs

A job can queue its own next run with `context.follow_up(tx, payload=None, *, run_at, key=None)`.
Use it for work that comes back later, such as checking a payment provider again in ten minutes,
instead of a schedule that runs every minute whether or not there is work:

```python
import time

def check_payment(tx, context, payload):
    # Payment belongs to this application.
    payment = tx.get(Payment, payload['payment'])
    if payment.status == 'pending':
        context.follow_up(tx, run_at=int(time.time()) + 600)
```

* The next run is written in the job's own transaction (the step's, for a resumable task). It is
  queued only if this run commits; a run that fails and is retried does not leave one behind.
* `payload` defaults to this run's payload. `run_at` is UTC seconds; the worker claims it then.
* It runs with this job's identity: the same account (read again when it starts), the same API
  key or AI assistant narrowing, or the same system role. It never runs as anyone else, such as
  the Administrator.
* `key` defaults to one per job and `run_at`, so the same run queues the same follow-up only once.
  Pass your own key to merge follow-ups from several runs.
* The next run is a new job with its own attempts and its own entry in Controls > Jobs.

## Schedules and operator commands

`jobs.schedule(name, task, payload, every=seconds, start_at=timestamp, user=user,
target=(Model, id))` creates an interval schedule. Intervals range from 60 seconds
to one year. `start_at` defaults to one interval from now. Names are unique and
use lowercase letters, digits, and underscores, beginning with a letter.
Calendar schedules pass `calendar=(expression, timezone)` so the schedule and its
calendar are written in one transaction; apps normally declare `CalendarSchedule`
instead of calling this directly.

Each worker pass first reads, on a plain connection, whether anything is due: a queued job,
a running job whose lease ran out, or a schedule. When nothing is due the pass writes nothing,
so an idle instance never takes the write turn. When something is due, the worker ticks the
schedules and claims the next job in one write transaction. Each tick processes at most 100 due
schedules. An occurrence and its next due time commit together. After downtime,
missed intervals coalesce into one job and the next time advances to the next
anchored interval. An unknown task disables its schedule and writes a private log
entry. `CalendarSchedule` (or `@cron`) takes a five-field numeric cron expression
(`*`, lists, ranges, and steps) evaluated in an IANA time zone, the instance zone by
default; nonexistent local times are skipped and ambiguous ones run once. Each
release reconciles declared calendar schedules: a changed expression, zone, or task
is applied, a removed schedule is disabled, and declaring it again re-enables it
with a fresh due time. There is no separate scheduler service. Eva's scheduled tasks are
calendar schedules named `eva_task_<id>` that belong to people, so releases leave them alone
([Scheduled tasks](eva.md#scheduled-tasks)). Disable a schedule
with `set_schedule_active(name, False)`; this does not cancel jobs already queued,
and reconciliation never re-enables a schedule an operator disabled.

For the tenant Playground, replace the paths, tenant, record, and account IDs with
values from that catalog:

```bash
.venv/bin/python -m examples.playground.manage --root /var/lib/evlet jobs acme
.venv/bin/python -m examples.playground.manage --root /var/lib/evlet schedule-progress acme daily_progress 1 --every 86400 --actor-id 1
.venv/bin/python -m examples.playground.manage --root /var/lib/evlet disable-schedule acme daily_progress
.venv/bin/python -m examples.playground.manage --root /var/lib/evlet retry-job acme 7
```

Only failed jobs can be manually retried. Retrying resets the attempt count and
keeps the same external idempotency key. The account selected for a schedule is
checked by the worker at execution time, even if the CLI was run by an operator.

The rendered tenant deployment runs jobs inside the API process: `evlet.service` sets
`EVLET_TENANT_JOBS=1`, so `TenantApplication` takes each active tenant's job steps through that
tenant's write queue, as `evlet serve NAME --jobs` does for one instance. Rendering with
`separate_worker=True` writes the older layout instead: the API without jobs plus
`evlet-worker.service`, which shares the API's service user, catalog path, private umask, and
filesystem restrictions. Both units optionally read `/etc/evlet/server.env`. Review and apply them
through the existing deployment process; rendering does not start them. Stop the API (and the
worker, if you use one) before backups, database upgrades, or restoring state. See the
[tenants on one server](../operations/tenancy.md) for the server boundary.
A separate worker writes from a second process, outside the API's write queue, so long job steps
can make API writes wait; keep job steps short there.

## Schedules in an app definition

```python
from evlet import AppDefinition, Schedule, Task

def refresh(tx, context, payload):
    pass  # Use the existing transaction API for short, bounded work.

app = AppDefinition(
    tasks=(Task("notes_refresh", refresh),),
    schedules=(Schedule("notes_hourly", "notes_refresh", every=3600),),
)
```

Schedule registration does not execute jobs. `dev` or `serve --jobs` runs the
existing queue and scheduler. System tasks are trusted; user-initiated actions and
jobs retain the existing account, row and field checks. See the jobs guide for
lease, retry and external-effect limits.

## Background work in a flat app

A flat app declares trusted background work in `services/`, beside its `@api` and `@cron`
functions: module-level `Task` and `Schedule` objects. Unlike `@cron`, which runs as a synthetic
user with a limited role, these handlers get the same job context and database session as tasks
passed to `JobQueue`: `handler(tx, job, payload)`, resumable steps and checkpoints, follow-ups and
`job.business(tx, ...)`. They run as trusted code with full database access, so the install trust
question lists them.

```python
# apps/finance/services/background.py
from evlet import Schedule, Task
from finance.models import Payment

def drain(tx, job, payload):
    # One queued payment per step; returning None ends the job.
    rows = tx.list(Payment, filters={'status': 'queued'}, order_by='id', limit=1)
    if not rows:
        return None
    tx.update(Payment, rows[0].id, status='sent')
    return rows[0].id

def nightly(tx, job, payload):
    ...  # Check the books with the session tx.

drain_queue = Task('finance_drain', drain, resumable=True)
nightly_check = Task('finance_nightly', nightly)
every_night = Schedule('finance_nightly', 'finance_nightly', every=86400, payload={'books': 'main'})
```

* Every `Task` and `Schedule` object bound at module level in a services module counts, however it
  is made (a tuple assignment, inside `if`, from a factory). One object counts once, even when it
  is imported into another services module or bound to two names.
* Names start with the app's name and an underscore (`finance_drain`); names starting with
  `eva_task` belong to Eva. Two objects with one name, in one app or across apps, fail the build
  before anything is activated, naming both apps. A schedule must run a task its own app
  declares, and a schedule name an earlier app declared, or one not declared in `services/` (an
  operator's or an `AppDefinition`'s), is never taken over.
* The trust question lists the names written as literals in `Task(...)` and `Schedule(...)` calls,
  and warns about full database access whenever `services/` uses either class.
* `evlet install` and `evlet migrate` register them, as they do `@cron` schedules: a new schedule
  is due one interval after it is registered. Reloading keeps its next run and an operator's
  disabled state; a changed task, payload or interval is applied (a new interval also sets a new
  due time). A schedule the app no longer declares is disabled and kept with its job history, and
  Controls stops listing it; declaring it again enables it with a fresh due time, unless an
  operator had disabled it before it was removed.
* A removed task leaves its queued jobs in the queue: they fail with "Task is no longer
  registered" instead of being deleted.
* `Schedule` is an interval. For a time of day, use `@cron`, or let a task queue its next run with
  `job.follow_up(tx, run_at=...)`.

## Jobs in Controls

The page has two panes. On the left is a list of the jobs: every task a schedule runs or a
recent run used, with All on top. Each shows how many of the recent runs are its own and the
state and time of its latest run. The right pane shows the selected job's schedules and its runs,
newest first; All shows every schedule and every run, with the job as a column. A run shows its
state (Queued, Running, Done or Failed), when it was due (the exact time on hover), its attempts
and, when it failed, the error. The selection is kept in the address as `?job=<name>`, so a
reload or a link opens the same job. The list is a set of tabs: the arrow keys, Home and End
move through it. On a phone it becomes a row of chips above the runs.

The server sends the schedules from the apps and the last 50 jobs across all jobs, so the
runs of one job are picked from those, and the page says so once 50 are listed. Pausing a schedule saves at once as the setting
override `schedule.<name>.active = false` and is applied with `set_schedule_active`; resuming
resets it. A pause for a schedule no app declares any more is listed under Needs attention.
Run now enqueues one job like the schedule would; a paused schedule must be resumed first.
The failed count in the menu and Needs attention covers every failed job. Retry works on failed jobs only, and the job
keeps its idempotency key.
A run that reports progress shows it under its status: done of total with a bar, and the job's
short message. While a run is running the page reads the list again every three seconds.

