# Upgrade Evlet on a server

On a server set up with `evlet setup --host --apply`, move an instance to a newer Evlet with:

```sh
evlet upgrade acme
```

It checks every affected service and prepares a copy of `.venv` outside the running environment,
then installs the new release into that copy with its pip. This uses the same index/mirror/offline
configuration as setup; failure discards the copy before stopping services. Its Python then prints a migration plan against a
staged database. Answering no, or failing installation or planning, leaves the live environment
and services unchanged.

After confirmation, it stops the services, captures final rollback backups including the last
accepted writes, verifies their lifecycle leases were released, and publishes the prepared
`.venv`. It migrates every affected instance before restarting any of them. Each restart runs
its checks and waits for `/health`.

On 0.x, the default upgrade stays within the current minor: 0.4.x installs the newest 0.4.\*,
never 0.5. From 1.0 it stays within the current major. `--to VERSION` selects an exact version;
an older version is refused because going back requires restoring matching data.

If multiple installed instances share the project environment, the command refuses before pip
unless you pass `--all-instances`. This plans, stops, backs up, migrates and restarts all of them.
A sibling with no installed `evlet-NAME.service`, such as a development instance, is planned,
backed up and migrated too, but not started; start it yourself afterwards:

```sh
evlet upgrade acme --all-instances
```

A backup failure keeps the original environment and restarts its services. A failure after
publication retains the previous environment and every database backup, and prints a complete
rollback sequence. That sequence is also stored in `.evlet-upgrade.json`. Recover the whole
group before another upgrade; see [Backups and recovery](backups.md). A successful
upgrade removes the temporary previous environment and retains the database backups.

Options: `--yes` upgrades without asking (needed without a terminal), `--service NAME` selects
the named instance's service (siblings use `evlet-NAME`), `--all-instances` includes installed
siblings, and `--to VERSION` picks the release. Preparing the environment needs space for one
copy of `.venv`.

**Evlet installed from source.** When the project's `.venv` has Evlet from source, such as
`pip install -e ~/src/evlet` from a git clone (pip records it in the dist-info's
`direct_url.json`), `evlet upgrade` leaves the framework alone: pip would replace the clone
with a release. It says so and names the place:

```text
Evlet is installed from source at /home/me/src/evlet, so evlet upgrade does not change the framework. Update that code with git. Backing up and migrating the instances on the code that is there now.
```

Update the clone with git first (for a non-editable source install, also reinstall it with
`pip install PATH`), then run `evlet upgrade acme`. After one question it stops the instance's
service if it has one, backs up and migrates every affected instance, then restarts the service.
A development project with no `evlet-NAME.service` simply backs up and migrates. `--to` is
refused, since git picks the version. A failed migration stops there and prints the
`evlet restore` command for each backup.

## Upgrading Evlet

`evlet upgrade <instance>` installs a newer Evlet in the project's `.venv` with pip, prints the
migration plan, then after one question backs up the instance, stops its service, migrates it
and runs `evlet restart --yes`. Each step after pip runs as a new `.venv/bin/python -P -m evlet`
process, so no step mixes old and new code. On 0.x it stays within the current minor (0.4.\*),
from 1.0 within the current major; `--to VERSION` picks another version after you read its
release notes. The site is down from the stop until the restart answers. When a step fails it
prints the rollback commands: stop, pip back to the old version, `evlet restore` the backup,
start.

## Restarting a service

On a server set up with `evlet setup --host --apply`, restart an instance with
`evlet restart <instance>` rather than `sudo systemctl restart` directly. It first checks
that the instance loads, its apps match `apps.lock` and import, its routes resolve, no
framework or app migration is pending, and its systemd unit runs `evlet serve` for that
instance. Any failure stops it before the service is touched, so the running site stays up.
Pending migrations are refused with `Run evlet migrate <instance> first`; the command never
migrates. After the checks it shows and runs `sudo systemctl restart evlet-<instance>`,
waits up to 30 seconds for `/health`, and prints the last 20 journal lines when the site
does not come back. `evlet restart <instance> --check` runs the checks alone, which is a
useful step before planned maintenance. Scripts pass `--yes`. See
[Restart a site safely](deploy.md#restart-a-site-safely).

A restart still drops requests in flight for the moment the process is down.

