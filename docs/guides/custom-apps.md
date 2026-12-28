# Custom apps

A custom app belongs to one instance. Its code is in the instance's own `custom_apps/` folder instead of the
project's `apps/`, so no other instance sees it, and it can have a Git repository of its own. Everything else is an
ordinary flat app: models, reports, services, hooks and migrations ([app layout](../reference/app-layout.md)).

```text
instances/acme/
  apps.lock                  the entry of a custom app has "custom": true
  custom_apps/
    visits/                  the version the instance runs
    .drafts/visits/          its next version; nothing in it runs
```

Evlet loads an app whose `apps.lock` entry has `"custom": true` from `custom_apps/`, and every other app from the
project's `apps/`:

```json
"visits": {"version": "0.1.0", "source": "custom_apps/visits", "commit": "…", "sha256": "…", "custom": true}
```

A custom app can depend on apps of the project and on the instance's other custom apps. An app of the project cannot
depend on a custom app. Within an instance a name is used once: a custom app cannot take the name of an app of the
project.

## From an AI assistant

An admin's MCP client ([MCP clients](mcp-clients.md)) can create, install and change custom apps while the instance is
running:

| Tool | What it does |
| --- | --- |
| `custom_app_list` | The custom apps, their versions, repositories and waiting drafts, and the project apps installed. |
| `custom_app_create` | A new app, as a draft with a sample model. |
| `custom_app_fetch` | An app from its Git repository, as a draft. |
| `custom_app_files_list`, `custom_app_file_read` | The files of the draft, or of the installed version when there is no draft. |
| `custom_app_files_write`, `custom_app_file_delete` | Change the draft. The first change copies the installed version. |
| `custom_app_discard` | Remove the draft. The installed version stays. |
| `custom_app_apply` | Install the draft, or update the installed app to it. |
| `custom_app_push` | Push the applied commits to the app's own repository. |
| `custom_app_pull` | Put the draft at a branch, tag or commit of that repository. |
| `custom_app_status` | The result and output of a fetch, pull, apply or push. |

Only `custom_app_apply` runs a draft. It asks for approval in Evlet, and the approval holds for the draft as it was
then: a later change needs a new one. It then:

1. plans the change and writes the migration for changed models. A migration that needs a decision stops here, with the
   file to finish in the draft;
2. commits the draft in the app's own repository;
3. stops the instance, backs up its database, swaps the folders and installs;
4. starts the instance and checks `/health`.

When a step fails, the previous version and its database are back and the draft is kept. Changes people saved between
the backup and the failed check are lost with it, as in any restore; the instance is not serving for nearly all of
that time. The instance does not answer for a moment while it restarts, so a client reads the result with
`custom_app_status`.

### Who can use the tools

App code is Python that runs as the project's Unix user: it can read everything that user can, including the project's
other instances. So the tools are there only when all of this is true:

- the project's endpoint runs the instance (`evlet serve` or `evlet dev`, [Project endpoint](../operations/project-endpoint.md));
- the instance allows it. In development it does; in production the server owner sets it in `config.py`:
  `Instance(..., custom_apps=True)`. `custom_apps=False` turns the tools off everywhere;
- the person has the built-in `admin` role. Eva and API keys never get these tools;
- for a change, **MCP and AI** in Controls allows changes, as for every other write ([Tools](../reference/tools.md)).

`custom_app_push` is approved in Evlet as well, because it sends code out of the server.

## Shared hosting

In [shared hosting](../operations/production.md#shared-hosting) the instances of different customers run as one Unix
user, so one customer's app could read another customer's data. Until Evlet isolates those instances from each other, custom
apps are off there: they cannot be created, fetched or installed, and an instance that has one does not start. A
customer who needs one now gets a project of their own, under its own Unix user.

## A repository of its own

A new custom app gets a local Git repository with its first apply, and each apply is one commit. To connect it to
GitHub, create an empty repository there, give the server's SSH key write access to it, and call `custom_app_push` with
its `url` (`https://` or `ssh://`). After that:

- `custom_app_push` pushes what has been applied since. It never forces;
- `custom_app_pull` puts the draft at `main`, or at the `ref` you name, and `custom_app_apply` installs it. It refuses
  when the draft has unapplied changes, or commits here were never pushed.

Connecting an app to a repository does not change `apps.lock` and needs no migration.

## From the server's shell

`--custom INSTANCE` puts the app in that instance. The other commands are the usual ones, with the instance stopped:

```sh
evlet app visits --custom acme
evlet app --get https://github.com/company/visits.git --custom acme
evlet app --list --custom acme
evlet install visits --instance acme --trust
evlet makemigration visits --instance acme --name colour --trust
evlet migrate acme --trust
```

## Python packages

The instances of a project share one Python environment, so installing a custom app never installs packages. One that
requires a package the environment does not have is refused, with the package named; the server owner installs it.

## Backups

The code of a custom app is on this server only until you push it. `evlet backup --with-files` puts `custom_apps/`
into `<time>-files.tar.gz`, and archiving an instance keeps the whole folder.
[`evlet export`](../operations/export.md) takes the custom apps along, but not their drafts. `evlet import` does not
install Python packages for a custom app: add those to the new project's `.venv` before you serve the instance.
