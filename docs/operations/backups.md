# Backups and recovery

An instance keeps four SQLite files in `data/`: `database.sqlite3`, `sessions.sqlite3`,
`logs.sqlite3` and `eva.sqlite3` ([database choices](production.md#database-choices)).
They are one set.

`evlet backup --instance acme` copies all four into `data/backups/` as
`<time>.sqlite3`, `<time>-sessions.sqlite3`, `<time>-logs.sqlite3` and `<time>-eva.sqlite3`.
`--to DIR` writes them somewhere else. It uses SQLite's online backup API from one read
snapshot of the four files, so the server may keep running. It checks there is room first.

`evlet restore <backup> --instance acme` replaces the four files with a set. Give it the main
file of the set; it finds the others next to it. Stop the server first: restore holds the
instance lock and refuses while the instance is in use. It asks you to type the instance name;
`--yes acme` answers for automation and must name the same instance. The files it replaces are
copied into `data/backups/` first, named `<time>-before-restore`. `apps.lock` is set to what the
restored database says was installed, so run `evlet migrate acme` after restoring an older
backup.

An older single-file backup restores too. Its
sessions, logs and Eva are still inside it, so restore clears the other three files and says to
run `evlet migrate acme`, which moves them out again before you serve.

Backups hold only the database unless you add `--with-files`, which also writes
`<time>-files.tar.gz`: the instance's `files/` folder (uploaded attachments) and its `custom_apps/`, readable by its
owner only (mode 0600), symbolic links left out, with the instance's `sites/` folder. Without
`--with-files`, an instance with [sites](../guides/sites.md) gets `<time>-sites.tar.gz`, its `sites/` folder
alone. Restore either by extracting it into `instances/<name>/` with the server stopped; `evlet
restore` leaves both folders as they are. `evlet backup` never copies `secret.key`; it prints
a reminder after every backup. Without that key a restored database cannot open its saved
connector, mailbox and two-step secrets, so keep a copy of it, and of the app sources, stored
apart from the database backups (whoever holds both can read those secrets).
Tools that remove or reset an instance can list the set with `evlet.writes.data_files(path)`.
Do not remove app source used by an instance. Calendar `@cron` schedules reconcile
changes while preserving operator-disabled state and history. Changing a legacy
interval schedule's task, payload or interval needs a later explicit
schedule-update API; unchanged schedules retain their due time and activation.

Evlet keeps the four SQLite stores. Records, audits and business invariants remain in the main
file; session, log and Eva writes retain their independent writer lanes. No database server or
additional service is required.

## Backups

Controls field changes, `evlet backup` and installation backups use the same complete-set copier.
For a split instance, keep the main backup, its `-sessions`, `-logs` and `-eva` files, and the
adjacent `.sqlite3.manifest.json` together. The manifest checks every member's SHA-256 digest.
An old single-file backup remains supported; a partially completed split is backed up as a
complete set, including tables that have already moved.

A brief SQLite `BEGIN IMMEDIATE` barrier excludes writers across processes while a separate
reader pins all four snapshots. The barrier is released before the online copies. Busy writers
can make the command fail with the normal SQLite timeout; retry the backup after they finish.
This does not make ordinary multi-file WAL transactions crash-atomic.

Back up `secret.key`, configuration, app sources and any external object/file storage separately.
The database set is not a substitute for those operator backups. A restore validates all members
before changing live data and preserves a safety backup of the current database set. When the
current set is itself damaged or incomplete, which is often why you restore, its files are copied
as they are into `data/backups/<time>-before-restore-files/` instead, and the restore goes ahead.
A main-only backup that Controls made of an instance whose sessions, logs and Eva had already
moved into side files is refused as incomplete; restore a complete set.

## Interrupted installation or restore

An instance must be stopped for replacement. Before publishing a generation, Evlet fsyncs its
staged files and writes `.install-journal.json`. It retains those files until all live database
members and `apps.lock` are durable and the journal deletion has been fsynced.

Startup refuses an instance with a pending journal. Run `evlet migrate INSTANCE` to replay the
retained generation; replay can itself be interrupted and retried. Keep the journal and its
`data/.publish-*` directory together until recovery succeeds. Do not remove a lock or journal
to force startup.

Old-format journals have only `before`/`after` main-file metadata. They cannot prove which side
files survived an interruption, even when the main file appears new. Restore an explicitly
selected complete backup with `evlet restore BACKUP --instance INSTANCE --yes INSTANCE` instead
of accepting that ambiguous generation. Pre-split single-file backups still restore; run migrate
afterward to move their side tables into the current layout.

## Connections, logs and key rotation

The idle pool keeps at most two attached connections per Database and eight across the process,
independent of worker identities. Idle entries older than 60 seconds are pruned at the next pool
operation. Active connections belong to their admitted requests and are never evicted. Closing a
Database invalidates older checkouts so their return cannot refill its idle pool.

Shutdown drains requests before closing databases. Database close joins an in-flight log writer
and drains accepted queued writes. Failed batches remain queued and close reports an error.
The retry backlog is capped at 4,096 best-effort metadata writes. A prolonged storage failure
discards the oldest excess metadata, increments `database.logs.dropped`, and emits a rate-limited
warning. Business records and their audit entries use synchronous transactions and are unaffected.

Key rotations hold an interprocess lock from keyring read through commit and pruning. The new
key is published only after all database writer locks are held, and old keys remain available
until the re-encrypted values commit. A competing rotation fails clearly and can be retried. Rotation also refuses while an
interrupted installation awaits `evlet migrate`, since the retained files are sealed with the
current keys.
The CLI also holds the instance's shared lifecycle lease, so restoration cannot replace its
files during rotation. Key-file replacement and its directory are fsynced.

## Project upgrades

`evlet upgrade INSTANCE` copies the project environment into a temporary staging directory,
installs the new release there, and plans against staged database copies. Declining the plan or
failing installation or planning leaves the live environment and services unchanged.

If other installed instances share `.venv`, use `--all-instances`. Evlet validates every service,
stops them, captures final rollback backups including the last accepted writes, checks that
their lifecycle leases were released, and only then publishes the prepared environment.
A backup failure keeps the original environment and restarts its services.
Evlet migrates every instance before restarting any of
them. `--service` overrides the selected instance's unit; siblings use `evlet-NAME` units.

A failed publication restores the original environment when possible. After publication, a
failed migration or restart retains the previous environment and every database backup, and
prints exact rollback commands. The same commands are recorded in `.evlet-upgrade.json`;
another upgrade refuses to proceed until that interrupted upgrade is recovered. Follow the
recorded stop, environment restore, database restore and restart sequence for the entire group.
After a successful health-checked restart, the temporary previous environment is removed;
database backups remain under each instance's configured backup directory.

Preparing an environment needs free space for one copy of `.venv`; database backup and migration
space checks remain separate. A project-level interprocess lock excludes concurrent upgrades.

## Backup and restore

Define and test an acceptable recovery point and recovery time before launch.
Encrypt backups, limit access, retain multiple generations, and keep a copy outside
the application host. Retention alone is insufficient without restore tests.

For SQLite, `evlet backup --instance NAME` copies the four database files as one set into
`data/backups/` (or `--to DIR`) with SQLite's online backup API, from one read snapshot, so a
running server may keep working. `evlet restore BACKUP --instance NAME` puts a set back with the
server stopped, after keeping the files it replaces; it also restores an older single-file backup, which the next `evlet migrate` splits. Backups
hold only database files, plus the instance's `sites/` folder when it has [sites](../guides/sites.md): keep
`secret.key`, `files/` and the app sources with them.

Database attachment bytes are transactional with their metadata. Local/S3 file
attachments require a coordinated backup of database metadata, namespace markers,
and all referenced bytes. Stop uploads and orphan collection while making a
consistent filesystem copy; preserve object versions/retention for remote bytes.
Restoring database metadata alone can leave missing or mismatched attachments.

Restore first into an isolated database and private storage namespace with workers,
schedules, outgoing integrations, and public routing disabled. Verify:

- Schema and migration history match the release.
- Representative records, exact numeric totals, and links are intact.
- Authentication, permissions, private attachments, and tenant boundaries behave as expected.
- Pending/running jobs and missed schedules are reviewed before enabling workers.
- Restored session tokens are revoked when the incident/recovery policy requires it.

Only route traffic after the restored application passes health and authenticated
smoke checks. Preserve the failed state for investigation. A code rollback is safe
only when its models accept the current schema; otherwise restore the matching
backup in isolation and follow the same cutover checks.

