# Performance and limits

Evlet has real SQLite benchmarks and regression tests ([benchmarks](../internal/benchmarks.md)).
Results are local measurements of this workload, not estimated scale or production
capacity guarantees. The framework's larger tenant and employee-count targets
remain unvalidated.

## Implemented hardening

- Indexed session revocation, session expiry, and login-limit cleanup. Query-plan
  tests verify SQLite uses those indexes.
- Duplicate security headers rejected before authentication.
- Real concurrent read-modify-write tests and multi-tenant replay/revocation stress.

- Trusted batch code walks any number of aggregate groups a page at a time
  (`tx.aggregate(..., limit=, after=)`), each page one keyset query, and takes `in` lists of up
  to 30,000 values. Tests walk 20,000 groups 500 at a time with a traced Python peak under
  1.5 MB; holding all groups at once takes about 5.7 MB.

- Request deadlines. A report run, export or print (`POST /api/_reports/...`) only reads, and its
  database work stops after `EVLET_REPORT_SECONDS` (default 300; `0` turns it off): SQLite's
  progress handler interrupts the running statement and the request answers 504 "The request took
  longer than its time limit". `EVLET_REQUEST_SECONDS` sets the same limit for every other request
  and is off unless set; a write it interrupts rolls back. When the client of a report disconnects,
  its work is interrupted five seconds later, and stopping the server interrupts running report work
  at once, so abandoned runs free their worker and do not hold up a restart.
  (`evlet.database.Deadline`; the limit is checked every few thousand SQLite instructions.)
- List totals. A list page with fewer rows than its limit already tells its total, so
  `Database.page` skips the second, counting scan for it (the common case for a search with few
  matches). `Session.count(..., cap=n)` (and `Database.count`) counts at most `n` rows in one scan
  that stops there, for callers that show "n+" instead of an exact total.
- Response encoding. JSON responses are encoded in the request's worker thread, not on the event
  loop, so a large detail or report page does not stall other connections or stream heartbeats.
- Event streams share one poller per application (see [Jobs and realtime](../guides/jobs.md)).

SQLite writes remain serialized per file. Neither additional API workers nor these local benchmark
numbers establish parallel write capacity or production readiness.

**One web process per database.** Sign-in limits (`evlet_login_limits`) live in the database and
hold across processes. API key rate limits (300 requests per key and minute), the remote MCP and
connection-test limits, the write turn and the tenant application cache are kept in the process,
so several workers serving one database each count them separately (four workers allow four times
the rate). Run one web process per database (the generated service files pass `--workers 1`); at
startup the server logs a warning when it sees more (`uvicorn --workers N` or `WEB_CONCURRENCY`).

## Measurement limits

The JSON records CPU/model/RAM, versions, database settings, dataset sizes, load
time, request latency/throughput, write-transaction duration, reporting latency,
index comparison, database size, client CPU, client peak RSS, and frontend assets.
On macOS peak RSS units are bytes; on Linux they are KiB. CPU is process CPU time
and can exceed elapsed wall time with concurrent threads.

Database bytes include SQLite database/sidecar files.
Frontend gzip size is the sum of separately compressed asset files. The existing
748.67 kB JavaScript chunk remains a build advisory; it was not hidden by increasing
the warning threshold.

## Current SQLite capacity roadmap

SQLite is the supported backend. The older PostgreSQL measurements are historical; no
removed adapter or unvalidated concurrent-writer mode is part of this roadmap.

Before promising a customer size, run the existing benchmarks and a socket/proxy workload
on the intended CPU, RAM and local disk, using disposable copies of representative data.
Include invoice/stock postings, indexed lists, reports/PDFs, sign-in, uploads, Eva (if enabled)
and scheduled jobs in the customer's expected proportions. Record these together:

| Evidence | Decision it supports |
|---|---|
| p50/p95/p99 successful-request latency, 503 rate and offered/admitted throughput | Set the HTTP lanes and the acceptable peak workload |
| Maximum and p95 write-hold/wait time for each SQLite file | Shorten transactions or split bounded job steps before increasing concurrency |
| Steady/peak RSS, password-hash peak, CPU and disk latency | Leave headroom for authentication, rendering, backups and traffic bursts |
| Job age, bounded-step duration and retry rate | Reserve background capacity without delaying interactive writes |
| Four-file backup duration, restore check and measured recovery time/data loss | Agree on recovery objectives and verify them before rollout |

Sign-in is CPU- and memory-bound by design: one password hash takes about 0.3 s and 128 MiB, so
one hashing slot signs in about three people a second, and a burst waits briefly for a slot
rather than being refused (see [sign-in limits](production.md#sign-in-limits-and-password-hashing)).
HTTP lane defaults scale with the CPU count and each lane's queue is bounded, so a surge beyond
it is answered 503 at once (see [bounded HTTP work](production.md#bounded-http-work-and-correlation)).

Repeat at normal demand, a bounded burst and recovery after overload. Check correctness:
no duplicate postings/numbers, lost updates or partial business transactions; cancellations,
worker restart and retries must preserve the documented guarantees. Record hardware, version,
settings, model/data shape and test duration alongside the raw measurements. Existing local
results are examples, not an SME headcount or capacity tier.

First improve indexes, bounded queries, response size, transaction hold time and admission.
Scale independent tenants onto separate processes/hosts only with their complete data/storage
and recovery procedure. More HTTP workers cannot create concurrent writes in one SQLite file.
If a representative single-tenant workload still misses its agreed targets after those steps,
treat a new persistence/concurrency design as a separate measured project with its own
correctness, migration and recovery proof; do not promise it as a configuration switch.

## Release checks

Local validation on 29 October 2026 passed the complete backend suite (307 tests
in the final collection). All 80 frontend tests and the production build passed.
Source/wheel builds and installation into a clean environment passed. The base wheel
ran without optional dependencies.

The framework wheel is 72,452 bytes for this build. This excludes Python, Node and
application assets, so it is not the complete deployment footprint.

## Busy writing on SQLite

SQLite lets one writer at a time change a file. Before 0.4.3 every other writer waited inside
SQLite, which retries at random rather than in order, so a long job could keep requests waiting
for seconds and then fail them with "database is locked". From 0.4.3 an instance keeps four
SQLite files and its writers take turns.

**Four files.** `data/database.sqlite3` keeps records, the audit trail, the activity, the job
queue (with job progress and checkpoints), accounts, roles and settings: everything that must
save in the same transaction as a record. `data/sessions.sqlite3` keeps sign-in sessions,
two-step tickets and sign-in attempts. `data/logs.sqlite3` keeps the tool-call log, public rate
counts and proxy header notes. `data/eva.sqlite3` keeps Eva's chats, messages, files, usage and
tasks. All four use WAL. Every connection attaches the other three, so SQL names tables as before
and joins across files work. A database file with another name, such as `app.sqlite3`, has
`app-sessions.sqlite3` and so on next to it.

A write locks only the file it changes. `database.transaction()` writes the main file, and
takes the turn of a side file only when it touches one of its tables.
`database.transaction(store="sessions")` (or `"logs"`, `"eva"`) writes that file only; changing
any other file there is refused. Sign-in, sign-out, the tool-call log and Eva's run writes use
these, so a long job step on the main file never holds them up.

SQLite cannot enforce a foreign key from one file to another, so Evlet checks those links
itself: sign-in requires an active account, and at startup sessions, Eva chats, files and tasks
of an account that no longer exists are removed, along with the schedule of an Eva task that is
gone. After a crash the main file is atomic as before. The other files are best effort for the
last moment of writes: a session started or a log line written just before the crash may be
missing.

**Turns.** Inside one process each file has a line of writers (`evlet/writes.py`). Requests
wait in one queue and job steps in another, each first come first served. When the file is
free the oldest request goes next, unless the oldest job step has waited 0.25 seconds: then it
goes, so a job is never starved by a stream of requests. A resumable job gives up its turn after
every step and joins the back of the line. While people are writing (someone waited during the
step, or wrote to the file in the last second), a job rests after each step for as long as the step
held the file, and requests that arrive meanwhile go at once. So under load a job gets about half
of the file's time and keeps going; a job on its own runs at full speed. A writer that waits more than 5 seconds
(`Database.write_wait`) gets the usual "database is locked" error, answered as before. Other
processes, such as a CLI command or a second server process, are not in the line: against them
SQLite's own busy wait still applies.

**Reads take no turn.** A read-only context (`business.context(user, readonly=True)`, which reports,
report filters, CSV export, draft and calculation previews and print rendering use) runs in
`Database.read_transaction()`: a deferred SQLite read transaction on a pooled connection with
`PRAGMA query_only` on. It takes no turn and no write lock, so a report that reads for seconds
never holds up a save, a job step or an audit write; WAL lets writers commit alongside it. Its
reads all see one snapshot, taken at the first read, and the same row, field and action checks
apply. Any write inside it is refused. (It used to open a write transaction, so every save
waited for the report and failed after `write_wait`.)

**Slow writes.** A write transaction that holds a file longer than 1 second logs a warning
naming the file and the request (`POST /api/...`) or the job (`job #12 import_invoices`). Set
`Database.slow_write` to another number of seconds, or to `None` to turn it off.

**Batched counters.** Busy last-seen writes (an API key's last use, an AI assistant's call count
and last use, proxy header notes) are added to a list in memory and saved by one background
thread about every 250 ms, in one short transaction per file. Adding never touches SQLite, so a
request never waits on them. They are saved on shutdown (`Database.close()`, the ASGI lifespan
and at process exit). A crash can lose the pending batch; failures can extend that window.
The best-effort metadata backlog is capped at 4,096 entries, with a dropped counter and
rate-limited warnings when full; business records and audit transactions are unaffected. Pages that show
these numbers save the batch first. Tool-call rows are not batched: the per-minute MCP rate and
the order of the log read them, so each is one short write to `logs.sqlite3`.

**Connections.** Idle connections use a cross-thread pool: at most eight per `Database`
(the default HTTP read lane's workers, so concurrent requests reuse open connections and their
page cache instead of opening four files each) and, across every database and tenant of the
process, `EVLET_IDLE_CONNECTIONS` (1 to 1,024). By default that follows the process's file
descriptor limit, since an attached connection can hold twelve descriptors: a quarter of the
limit, between 8 (a 256 limit, as on macOS) and 32 (a limit of 1,536 or more). Idle connections
expire after 60 seconds, pruned on access. Active connections are never
evicted. Reuse requires the same four files on disk; a restore or replacement invalidates
old handles, and an open transaction is rolled back before caching. `Database.close()`
drains in-flight log flushing and invalidates old checkouts so they cannot repopulate the
idle pool. See [backups and recovery](../operations/backups.md).

## Owned tables

Documents with owned tables (`Table(Child)`) load, save and page with a bounded number
of SQL statements. Rows load one table level at a time: one statement per chunk of 500
owner IDs, using window functions to keep the first rows per owner and count the rest.
Row scopes are applied in the same statement for reads, and with one statement per level
when a write needs the hidden rows. Link and Reference targets are checked once per target
model and chunk, not per row. Reads, title-only saves and saves that change a few rows use
a statement count that does not grow with the number of rows. Writes still cost one
statement per row they create or change: one INSERT per created row and one UPDATE per row
whose values change (a change set updating 100 rows with a new nested row each runs about
330 statements). Deletes and position-only changes are batched.

Reproduce from the checkout (a temporary SQLite file, authenticated ASGI requests, no
socket):

```sh
.venv/bin/python scripts/benchmark_lines.py
```

`tests/records/test_large_documents.py` counts statements with `sqlite3` trace callbacks and asserts upper
bounds: 12 for a detail of 1,000 rows and 10 for one of 100 rows with 9 nested rows each, 35 for a
title-only PATCH, and 37 for a one-row change set. A detail costs one statement to name who created
and last changed the record ([Record times](../reference/models.md#record-times)), once per request.

## Team row scopes

A `Hierarchy.team` scope (see [Team and hierarchy scopes](../concepts/permissions.md#team-and-hierarchy-scopes))
is one non-correlated `IN (WITH RECURSIVE ...)` subquery. The database computes the team once
per statement, not once per row: SQLite materializes it (`MATERIALIZE evlet_team`) and finds
each level with the parent index. The recursive step joins on `parent >= id AND parent <= id`.
The range join keeps a database from choosing a hash join that scans the whole table at every
level. SQLite plans it the same as a plain `=` join. Declare the parent Link with `index=True`;
without it each level scans the table.

Each statement that applies the scope recomputes the team, so its cost grows with the team
size. A list page applies it to the page, the count and one batched Link check per target
model (list pages serialize their rows in one batch). A single-record check (detail, write,
action, attachment) also computes the whole team. `tests/access/test_team_scopes.py` asserts the
SQLite plan.

Reproduce from the checkout (a temporary SQLite file, authenticated ASGI requests, no socket):

```sh
.venv/bin/python scripts/benchmark_hierarchy.py
```

The data set has 10,000 employees with 10 leave rows each (100,000 rows): a manager over a
chain 500 levels deep, a manager over 5,000 reports in a ten-way tree four levels deep, and
4,498 others reporting to the chief. A leaf sees one employee. Each case checks the
returned total against the expected team.

## Record search

`GET /api/{model}/search` ([Search and Link options](../guides/search-and-link-options.md)) serves
Link dropdowns, record pickers and the search bar. For a model with `Meta.search_fields` it reads
**at most 200 candidates per query** (`CANDIDATES` in `evlet/search.py`), within the Link's filters
and the role's row scope. The first query reads rows whose title or a readable search field holds
the typed characters in order (`lower(column) LIKE '%b%o%x%'`, the pattern a bound value with `%`,
`_` and `\` escaped). Fewer than 200 means that was every match. When it fills up, a second query
reads rows whose title or a search field holds the text, and when that fills up too, a third reads
rows starting with it, since each kind ranks above the one before. No query sorts: each stops at its
`LIMIT`, so a common text such as `b` reads a few hundred rows instead of sorting every match on each
keystroke. Python ranks the candidates and keeps `limit` (at most 20). Building the options adds one query for their columns, one
per `F("link.field")` hop and one grouped query per aggregate part, each over at most 20 ids.

Limits:

- **A scan.** A `LIKE` that starts with `%` cannot use an index, so a fuzzy search reads every row of
  the model the filters and scope leave, in each searched column (up to nine: the title and eight
  search fields). Its cost grows with the table, not with the result. Filters on indexed columns and
  row scopes narrow it first. A text with many in-order matches but few text matches scans twice.
- **Bounded ranking.** When more than 200 rows match one query, the 200 kept are the first SQLite reads,
  not the best of that kind; a match beyond them is not ranked. Type more to narrow.
- **Case.** SQLite's `lower()` folds ASCII letters only, so for other scripts case must match.
- **Text.** At most 100 characters; spaces are ignored for the in-order match.
- **Models without `Meta.search_fields`** keep the list's search: the text inside a default search
  field, in the list's order, which stops at `limit` rows and stays fast at any size.
