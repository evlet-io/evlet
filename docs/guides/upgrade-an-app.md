# Upgrade or retire an app

Apps are shared source code; instances hold separate data. Evlet has no automated
app `upgrade` or `uninstall` command and does not clean up old backups. Use the
explicit workflow below.

`evlet backup` and `evlet restore` save and put back an instance's database
([Backups and recovery](../operations/backups.md)):

```sh
evlet backup --instance acme
evlet restore instances/acme/data/backups/20261112T061500000000Z.sqlite3 --instance acme
```

`evlet backup` copies the instance's four SQLite files into `data/backups/` while the
server may keep running. `evlet restore` puts a set back with the server stopped,
after keeping a copy of the files it replaces. Both hold only the database: keep
`secret.key`, `files/` and the app sources with them.

## Upgrade an app

1. Stop every instance using the app and any separate workers. Review the new app
   version, its dependency changes and appended migrations.
2. Keep a copy of the project while it is stopped, including app source,
   `instances/*/config.py`, `apps.lock`, databases and private files. Keep the Python
   environment's dependency lock too. `evlet backup --instance acme` makes a
   database backup you can put back with `evlet restore`. It, like the automatic
   backup `evlet migrate` writes, contains only database data, not uploaded files,
   `secret.key` or app source.
3. Update the app's source to the reviewed revision. For an app fetched from Git,
   fetch the remote and check out the app's reviewed tag or commit. For example:

   ```sh
   git -C apps/notes fetch origin
   git -C apps/notes switch --detach v0.1.1
   ```

   This tag belongs to your app, not to Evlet. The scaffold has no Git repository
   until you create one. For a local app, make and review the source changes.
4. Install any changed Python dependencies in the same environment. `evlet app
   --get` fetches a new app; it does not overwrite or update an existing app.
5. Migrate every affected instance, then start and check them:

   ```sh
   evlet migrate acme
   evlet serve acme
   ```

   Migration asks for trust when app contents change. Reviewed automation can use
   `evlet migrate acme --trust`. Do not skip a failed migration or manually edit
   `apps.lock` to force startup.

A changed installation is staged and checked before publication. On a migration
failure the current database and lock remain intact. Restore the matching old
source before restarting an instance whose migration failed. To go back to the
database as it was before a migration that succeeded, stop the instance, restore
the old source and run `evlet restore` with the backup `evlet migrate` printed. An unchanged
`migrate`, with the same apps and the same Evlet version, validates the current
instance without making another full backup.

### Seed data on new instances

An instance created after an app has shipped migrations starts from the current models: its
tables are made directly and the migration history is recorded without being replayed. Data steps
written for older model shapes do not run there. Starting records the app needs (units, tax
profiles, default settings rows) belong in `RunData(function, seed=True)`
([Seed data](../reference/migrations.md#seed-data)). On a new or baseline database, through `evlet
migrate` or at startup, every seed step runs in migration order after the tables are created; on
an existing instance it runs once, in sequence, when its migration is applied.

Because a seed step runs on today's schema on a new instance, it must work against the current
models: when a model changes, check that the seed steps that create its records still do. Make
seed steps idempotent, creating a record only when it is missing, so an instance that already
has some of the records keeps them unchanged.

## Retire an app

There is no supported in-place uninstall. Do not delete its source, remove entries
from `apps.lock`, drop its tables or remove its migration history by hand. Those
changes can break other apps and prevent startup.

You can keep the app installed and restrict its model access through permission
rules. If you need a site without it, create a new instance with only the retained
apps and use a tested application-specific export/import to move the records you
need. Verify links, accounts and private files before switching users. Preserve the
original instance and backups until the replacement has been checked.

## Move a project

Stop all servers and workers, copy the whole project, recreate its Python
environment and start the chosen instance from the new location. Local app lock
sources are project-relative, such as `apps/notes`; Git apps keep their remote URL
and commit. Ordinary folder moves do not need renewed trust.

Older locks used absolute local paths. Matching entries ending in `apps/<name>`
remain readable after a move. The next `evlet migrate <instance>` converts the lock
and database manifest together to the portable form. A source-content change still
requires trust. Keep `apps.lock` and its matching database together.

## Keep backups manageable

Changed installs and Evlet upgrades save a timestamped SQLite backup under the
instance's `data/backups/`: the main file `<time>.sqlite3` and its
`<time>-sessions.sqlite3`, `<time>-logs.sqlite3` and `<time>-eva.sqlite3`. `evlet backup` writes
the same kind of set. Keep or remove the files of a set together. Unchanged migrations do not add one. There is no retention command.
After verifying recovery, remove obsolete backup files according to your own
retention policy while keeping the source, lock and private files needed to restore
each retained snapshot. Never delete the active `data/database.sqlite3` file or its `sessions`, `logs` and `eva`
files.

