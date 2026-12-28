# Export and import a project

`evlet export` writes a project, or one instance of it, to one zip. `evlet import` recreates it in another
folder, on this server or another one. Only a project whose apps are all your own can be exported:
[apps that are proprietary](#only-your-own-apps) stay where they are.

```sh
evlet export                                   # the whole project, to <project>-<time>.zip here
evlet export --instance acme --out acme.zip    # one instance and the apps it needs
evlet export --with-secret-key                 # also each instance's secret.key

evlet import acme.zip                          # a new folder named after the exported project
evlet import acme.zip /srv/projects/acme-copy --new-ids
```

Run `evlet export` in the project (or pass `--project PATH`). `evlet import` needs no project: it makes one.

## What goes in the zip

- `project.json` (the project id, mode and `sources`);
- `apps/`, the source of every app in the project (with `--instance`, only the apps that instance has
  installed and the local apps they depend on), including each app's `.git`, so a later update from Git
  still knows where the app came from;
- for each instance, its `config.py`, `routes.py` and `apps.lock`;
- each instance's four database files, taken with SQLite's online backup API from one snapshot while it
  keeps serving, exactly as `evlet backup` takes them ([Backups](backups.md));
- each instance's `files/` (uploads) and `sites/`;
- each instance's own apps in `custom_apps/` ([Custom apps](../guides/custom-apps.md)), with their `.git`;
- `manifest.json`: the kind of export, the Evlet version, the project and instance ids, the apps, and the
  SHA-256 of every other member.

What never goes in:

- `.venv`, `.evlet/builds`, `node_modules`, `__pycache__` and compiled files: the import rebuilds them;
- `data/backups/` of each instance;
- drafts of custom apps that are not applied yet;
- `.evlet/` of the project: `project.db` (the endpoint's credentials and operation log), `.evlet/control/` and
  the management tokens, and `endpoint.json` (ports and hosts belong to the server);
- symbolic links;
- the Evlet framework. The import installs it from PyPI, so it never counts as one of your apps.

`secret.key` stays out unless you pass `--with-secret-key`. Without it, the copy cannot open the connector
secrets, mailbox sign-ins and two-step sign-in secrets saved in the database: set them again there. The command
says so each time. With the key, keep the zip as safe as the server itself. The zip is written readable by its
owner only.

## Import

`evlet import FILE.zip [DIRECTORY]`:

1. checks every member against `manifest.json`: nothing missing, nothing extra, every SHA-256 equal, and no
   name outside `project.json`, `apps/` and `instances/`. A damaged or changed zip is refused before anything
   is written;
2. refuses when the project id or an instance id is already live on this server, unless `--new-ids` is given.
   Projects on one server sit side by side (under the server agent, in `<root>/projects/`), so "this server"
   is the projects next to the new folder. `--new-ids` gives the copy a new project id and each instance a
   new instance id, as `evlet project new-id` and `evlet instance new-id` do;
3. asks whether you trust the apps (`--trust` answers yes), because building them runs their code;
4. unpacks into a hidden folder beside DIRECTORY, checks each database set as a restore does, makes the
   project's `.venv` the way `evlet setup` does (Python's `venv` and pip, with the Evlet version that made the
   export), and builds the apps there as `evlet build --trust` would;
5. moves the folder into place. Nothing is left behind when a step fails.

Evlet projects install with `venv` and pip, not uv: there is no `uv.lock`. The lockfile that matters is each
instance's `apps.lock`, which travels in the zip and still matches its database afterwards.

The import does not start anything. Serve an instance with `evlet serve NAME`, or add an endpoint with
`evlet setup --endpoint`. If the new server runs a newer Evlet, upgrade the project as usual
([Upgrade Evlet on a server](upgrade-a-server.md)).

## Only your own apps

Export refuses when any app in scope is proprietary, and names the apps:

```
Export refused: these apps are proprietary and may not leave this server: payroll.
```

The custom apps of the instances in scope are checked too. An app is proprietary when:

- its `pyproject.toml` says so:

  ```toml
  [tool.evlet]
  app = true
  proprietary = true
  ```

- or its `hooks.py` passes `AppDefinition(..., proprietary=True)`. Export reads this without running the app,
  so give it the literal `True`; a value it cannot read counts as proprietary;
- or its source, as `apps.lock` records it (or as its Git checkout says, for an app no instance has
  installed), starts with one of the `protected_sources`. They are source prefixes listed in the project's
  `.evlet/endpoint.json`:

  ```json
  {"port": 7999, "host": null, "instances": {}, "protected_sources": ["https://github.com/vendor-catalog/"]}
  ```

  Under the server agent, the agent keeps this list in `agent.json` and writes it into each project it
  manages. Evlet Cloud lists its catalog repositories there.

**On a server you host yourself, with shell access, this check is a courtesy only.** Whoever has the shell has
the files anyway, and can copy them without `evlet export`. The check is real only where the customer has no
shell, as on Evlet Cloud, where exports go through the project tool below.

## From the project endpoint

The project tool `export_create` (operate tier) runs the same export and the same check
([The project endpoint](project-endpoint.md#the-project-tools)):

- `instance` (optional) exports one instance; `with_secret_key` adds `secret.key`;
- a proprietary app refuses the call at once, naming the apps;
- it always asks for the owner's approval, in development too, and the approval says that anyone with the
  link can download the zip;
- it returns an operation. Its last output line is a download link,
  `https://<endpoint host>/_/project/download/<token>`, that works for one hour. The endpoint keeps only the
  token's SHA-256, in memory, so a restart of the endpoint ends every link. The zip waits in
  `.evlet/exports/` and is removed once its link has expired.
