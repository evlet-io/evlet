# Upgrade Evlet

Evlet's own tables (accounts, sessions, jobs, the activity and the rest) have a
version too. `apps.lock` and the database's installed manifest record the Evlet
version and the last framework migration an instance was migrated with:

```json
{"apps": {...}, "evlet": {"version": "0.4.0", "schema": "0007_money_scale"}}
```

After you update Evlet in the environment, `evlet serve` and `evlet dev` refuse to
start an instance migrated with a different Evlet version, with a message that
names both versions and asks you to run `evlet migrate`. A lock with no `evlet`
entry is treated the same way. To upgrade:

1. Stop every server and worker for the instance. Check each app's Evlet version
   constraint and the Evlet release notes.
2. Keep a copy of the stopped instance folder ([backups](../operations/backups.md)).
3. Run `evlet migrate acme`. It backs up the database first, then on a staged copy
   runs app migrations, then pending framework migrations, then the additive
   startup tables. Only a fully successful run replaces the database and lock.
   The output lists the framework migrations it applied and the backup path.
4. Start the instance and check it.

On a server set up with `evlet setup --host --apply`, `evlet upgrade acme` runs these steps
for you after one question, and prints the rollback commands when one fails
([Upgrade Evlet on a server](../operations/upgrade-a-server.md)).

When Evlet is installed from source, such as an editable install of a git clone in a development
project, update that code with git yourself. `evlet upgrade acme` then skips the package step,
says the framework is installed from source and where, and still backs up and migrates the
instances (stopping and restarting any `evlet-NAME.service`). `evlet migrate acme` stays
available for one instance at a time.

Framework migrations are ordered, checksummed steps recorded in the
`evlet_framework_migrations` table with the Evlet version that applied them. Some steps move
or drop data, so they run only under `evlet migrate`, after its backup.
`evlet migrate acme --plan` lists the pending steps without writing anything. The "Upgrading" notes of each release in
[CHANGELOG.md](../../CHANGELOG.md) say what an app must change.
Steps never run while an instance is served. If a step fails, the staged copy is
discarded and the database and lock stay as they were; restore the earlier Evlet
before restarting.

A database migrated by a newer Evlet, or whose recorded framework migrations differ
from the installed Evlet, is refused. Install the Evlet release that migrated it.
Do not delete rows from `evlet_framework_migrations` or edit the `evlet` lock entry
to force startup.

Applications started outside an instance, such as `evlet playground`, tests and
an `Application` built in your own code, apply framework migrations themselves when they start, so
a new database needs no extra step. Processes that start together take turns; the
first applies the steps and the others find them applied. Do not keep data you care about in those.

A source checkout carries a `.dev0` version between releases; a source build is not the same
artifact as the last PyPI release.
