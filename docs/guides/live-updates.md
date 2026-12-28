# Live updates

`EventStore(database, retention=1000)` stores bounded record invalidations in the
same transaction as a write. Retention can range from 100 to 100,000 events. HTTP
CRUD, parent/child saves, registered actions, and attachment changes publish the
affected parent record. A successful job publishes its declared target. Trusted
code writing directly through `Database` must call
`events.publish(tx, Model, id, deleted=False)` explicitly for other changes.

Authenticated routes are:

- `GET /api/_events`: establish a current cursor without replaying history.
- `GET /api/_events?cursor=<cursor>`: poll or replay a page.
- `GET /api/_events/stream?cursor=<cursor>`: stream named `evlet` SSE messages.

Each page contains `items`, `cursor`, `reset`, and `more`. An item contains only
`model`, `id`, and `deleted`, except `{"type": "inbox.changed"}`, which only the person whose
inbox changed receives (`EventStore.publish_user`), and `{"type": "config.changed"}`. No record fields, actor IDs, or payloads are included.
Cursors are opaque random tokens. A stale or foreign cursor returns `reset: true`
with a current watermark; clients reload their authorized records. Cursor `0`
requests the retained beginning. Pages scan at most 100 events and advance even
when permissions filter all their records. Follow `more` to drain a backlog.

The stream honors `Last-Event-ID` on reconnect, sends a page when new events arrive and a
heartbeat page at least every five seconds, and closes after a bounded run of about 25 seconds.
Open streams do not poll the database each: one poller per application (so per database, and per
tenant) reads the newest event number once a second and wakes every stream of that application
when it moves; each stream then reads its own permission-filtered page. An idle stream costs no
database work between its rechecks. Every page read rechecks the session, account, tenant/host
activation, and read permissions, so nothing is delivered after a revocation; an idle stream
notices it within about five seconds and closes with a named `unavailable` event. The number of
open streams per process is `EVLET_HTTP_STREAM` (default 64, at most 256). Browser clients
must still use authenticated reads to retrieve the latest values.

Current row scopes filter replay. Deleted rows cannot be checked against a current
scope, so deletion notifications are omitted for scoped rules. A record moved out
of a user's scope is also omitted. Such clients need an ordinary list refresh to
remove stale local rows. This event log is an invalidation hint, not an audit log
or a source of record contents.

A page an app writes itself gets all of this from `evlet.watch()` in the
[browser client](custom-pages.md#live-updates).

The Playground establishes its cursor before its initial list read, reconnects
SSE automatically, and falls back to polling after stream failures. Polling is
roughly every three seconds when healthy. If the initial cursor request fails,
its first successful recovery refreshes the displayed records before continuing
from the new cursor. Live refresh updates the current list and open details while
preserving unsaved form values. Navigating away or signing
out closes subscriptions and pending status checks. Job-status reads retry network
failures, including interrupted response-body downloads after HTTP 200, as well
as HTTP 408/429 and server errors after three seconds. Permanent access or
missing-record errors stop tracking; a new record or job cancels pending retries.
WebSockets are deferred;
these updates only require server-to-browser delivery.

