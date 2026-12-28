# Archives

Nothing in Evlet deletes a project or an instance. "Delete" is **archive**: the project or instance stops and its
folder moves, whole, to the server's archive root, where it waits until it is restored. Permanent removal is
**trash**, and only the server shell can do it.

## Where

- **One archive root per server.** `~/evlet-archives/` of the user that runs Evlet. `EVLET_ARCHIVES` sets another
  folder. A server agent passes its own root (`<agent root>/evlet-archives/`). The root may not be inside a project.
- **Folder names are for people.** `instance-<name>-<last 6 characters of its id>` or `project-<name>-<last 6>`,
  with a number added on a clash. Rename one if you like; Evlet does not read the name.
- **Inside**, the folder is kept as it was, beside an `archive.json`:

  ```text
  ~/evlet-archives/
    instance-acme-1sd9ve/
      archive.json
      acme/              config.py, apps.lock, routes.py, data/ (the database set and backups), files/, sites/
    project-shop-4kq2mw/
      archive.json
      shop/              project.json, apps/, instances/, .evlet/ (no .venv and no .evlet/builds)
  ```

  A project's `.venv` and `.evlet/builds` are left out: they are rebuilt on restore. Its instances stay inside it;
  they are not separate archives.

## Identity comes from inside

Every listing scans the root and opens each archive **read-only**:

- an **instance** is identified by the `evlet_instance` row of its own database: its id and the name it was made for;
- a **project** by its `project.json` (id and creation date).

`archive.json` holds only what those do not: the kind, the original path, the instance's project id, when and by
whom it was archived (`cli`, `portal`, `mcp` or `cloud`), the reason and the size. There is no index file that could
drift:

- a renamed folder still resolves;
- when `archive.json` disagrees with the database (or is missing), the archive is listed with state `mismatch` and a
  warning, and the database wins;
- a folder that is neither a project nor an instance with an id is listed as `unknown` and never touched.

## Archive

**An instance** (`evlet instance --archive NAME`, or the project endpoint's `instance_archive`):

1. It must be stopped: archive refuses while a server or another command uses it. Under a project endpoint the tool
   stops it first.
2. A final backup set is written into its own `data/backups/` ([Backups](backups.md)).
3. Its folder moves with `os.rename` when the archive root is on the same file system. On another disk it is copied,
   every file's SHA-256 is checked against the original, and only then is the original removed.
4. Its hosts leave Caddy. Under a project endpoint the routes follow the instance list at once. An instance with its
   own service and Caddy site (`evlet setup --host`) prints the `sudo` steps that remove them; `--apply` runs them.

Its project's `apps.lock` and other instances are untouched. The endpoint forgets its port and management token.
An instance with no database yet holds no data and has no id: it is refused; install an app in it, or remove its
folder on the server.

`evlet instance --delete NAME` is the same command: it archives.

**A project** (`archive_project` below; the server agent's `project_archive`): its endpoint must be stopped and no
instance in use. Each instance gets a final backup, the endpoint's Caddy route and TLS policy are removed from Caddy's
admin API, and the whole folder moves.

## Restore

```sh
evlet archives                       # kind, id, name, from, archived at, by, size, state
evlet archives restore 01hc1sd9vc1ye # also: evlet archives --restore ID
evlet archives restore 01hc1s --to /srv/evlet/projects/shop-again
```

`ID` is the full 13-character id or an unambiguous prefix of at least 4 characters. Names are not accepted: they
repeat.

- It goes back to its original path, or to `--to PATH`.
- It refuses when that path exists, or when the same id is already live: another instance of the project with that
  id, or another project with that id beside the destination (or, under an agent, anywhere on the server).
- **An instance** needs its project to be live. While the project is archived it says to restore the project first.
  The project endpoint's `instance_unarchive` restores only instances archived from that project, by archive id
  (`project_status` lists them under `archived`).
- **A project** gets a new `.venv` with this Evlet (`python -m venv` and `pip install evlet`, as `evlet setup`
  makes it). When it was archived with another Evlet version, run `evlet migrate` for each instance before serving
  it.

## Trash: the only permanent delete

```sh
evlet archives trash 01hc1sd9vc1ye             # asks you to type the full id
evlet archives trash 01hc1sd9vc1ye --yes 01hc1sd9vc1ye
```

- It asks you to type the full id; `--yes ID` answers for automation and must be the full id.
- It exists only on the shell. No API, MCP tool, portal page or Cloud call reaches it.
- Before it removes anything it appends one line to `trash.log` in the archive root: when, the kind, id, name,
  folder, original path and size.

## Disk

Archives count against the disk. Nothing is ever pruned automatically: trash what you no longer need.

## Python API

`evlet/cli/archives.py`, for the shell commands, the project endpoint and the server agent:

| Function | What it does |
| --- | --- |
| `root(agent_root=None)` | The archive root: `EVLET_ARCHIVES`, else `<agent_root>/evlet-archives`, else `~/evlet-archives` |
| `scan(archives=None)` | Every archive as an `Archive` (kind, id, name, path, content, original, project, archived_at, by, reason, size, state, warning; `to_dict()` for JSON) |
| `find(archive_id, archives=None)` | One archive by its id or an unambiguous prefix |
| `archive_instance(project, name, *, archives, by, reason, apply, run, out)` | Archive a stopped instance; returns its `Archive` |
| `archive_project(project, *, archives, by, reason, out)` | Archive a stopped project; returns its `Archive` |
| `unarchive(archive_id, *, archives, to, live, out)` | Restore; `live` is `{project id: path}` of the server's projects for the id check. Returns the path |
| `trash(archive_id, *, confirm, archives, by, log, out)` | The shell's permanent removal; `log(line)` receives the log line before anything is removed |

`out(line)` receives each line as it happens. Each refuses with a `ValueError` that says why.
