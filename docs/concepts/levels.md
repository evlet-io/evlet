# Agent, project and instance

Evlet runs on three levels. Each level operates the one below it and never reads its data.

| | Agent | Project | Instance |
|---|---|---|---|
| What it is | one per server: it manages the server's projects | a folder made by `evlet setup`: apps, instances, a Python environment | one site: the business app with its data |
| Lives in | `--root`, `/srv/evlet` by default | `<agent root>/projects/<name>/`, or any folder on a machine without an agent | `<project>/instances/<name>/` |
| Database | `agent.sqlite3`: the owner's credentials, keys and the operation log | `.evlet/project.sqlite3` (project.db): the same three | the instance database: business data |
| Process | the server's only systemd unit | a child of the agent; without an agent, its own unit or `evlet endpoint` | a child of the project endpoint; without one, `evlet serve` or `evlet dev` |
| API and MCP | the server and its projects | the project's instances, apps, backups and hosts | records, actions and reports |
| Never touches | project files and instance records | instance records | — |

Each level has its own services at `/api/_services/<tool>`, its own MCP address at `/_/mcp`, and its own owner.

## The instance

An instance is what [Projects, apps and instances](projects-apps-instances.md) describes: an isolated site with
its own database, accounts, files and `config.py`. Its people sign in to the desk; its AI clients use its MCP
address ([MCP clients](../guides/mcp-clients.md)). Everything below the instance is business data.

## The project

The project level exists as soon as a project has an endpoint ([The project endpoint](../operations/project-endpoint.md)).
The endpoint runs each instance as a child process, keeps the operation log, and gives the project's owner a portal
and the project tools: start, stop, back up, install and update apps, manage hosts. It reaches a running instance
only through the instance's management channel (`/_/manage/*`), never through its database or its `/api`.

A project without an endpoint has no project level: no project process and no project.db. Its instances are served
one by one, as they always were.

## The agent

The agent is one process per server, outside any project. It runs each project's endpoint as a child, owns Caddy's
one on-demand TLS ask, and gives the server's owner one HTTPS address with its own API and MCP to create, start,
stop and archive projects. It reaches a project only through the endpoint's control channel (`/_/project/*`), as
the endpoint reaches its instances. [The server agent](../operations/server-agent.md) sets it up.

A server without an agent keeps working exactly as before: a project endpoint is then its own systemd unit and
installs Caddy's global options itself, so only one project per server may have a public endpoint host.

## What the levels share

The agent and the project endpoint are built the same way (`evlet/cli/operating.py`):

- An `Application` over a small database that holds credentials and logs only, with one owner account: the
  framework's built-in Administrator.
- An operation log: one append-only row when an operation starts and one when it ends, with its origin (`cli`,
  `portal`, `mcp`) and its output.
- One operation at a time; another is refused until it ends.
- A supervisor that runs the level below as child processes on loopback and restarts a crashed child after 1, 2, 5,
  10, then 30 seconds.
- A control channel that answers only a loopback caller that is not behind a proxy and sends the right token; every
  other caller gets 404.

## Boundaries

- No level reads the data of the level below; it only operates it. The project tools never read records, and the
  agent's tools never read project files or instance records.
- Credentials are per level. An instance's accounts do not sign in to the project endpoint, and the project's owner
  does not sign in to the agent.
- The shell is above all three. Whoever has the server's shell has the files of every level.
