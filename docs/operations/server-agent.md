# The server agent

The agent is one Evlet process per server, outside any project. It runs each project's endpoint, and gives the
server's owner one address with its own API and MCP. It is the top of the three levels
([Agent, project and instance](../concepts/levels.md)). A server without an agent keeps working as before.

Evlet is not production ready, and the agent's tools may change within 0.6.

## Set it up

```sh
evlet agent setup --root /srv/evlet                                   # development: loopback only
evlet agent setup --host agent.example.com --apply                    # a server: asks for the owner password
evlet agent --root /srv/evlet                                         # serve it (what the systemd unit runs)
```

`evlet agent setup` makes the root folder (0700) with `projects/`, `agent.json` (0600) and `agent.sqlite3`. It is
safe to run again: the agent id, the database and the password are kept, and the options you give are updated.
`--root` defaults to `/srv/evlet`, or `EVLET_AGENT_ROOT`. The agent commands take no project: they refuse a root
inside a project.

With `--host HOSTNAME` it also writes `deploy/evlet-agent.service` (the server's only unit, which runs
`evlet agent`) and `deploy/evlet-agent.caddy` (the host, proxied to the agent on `127.0.0.1:7990`), asks for the
owner's password when there is none, and prints the `sudo` steps; `--apply` runs them, each shown first.
`--service-user` picks the account the unit runs as. Without a host the agent serves `http://127.0.0.1:7990` and
prints a one-time sign-in link when it starts.

| Option | What |
| --- | --- |
| `--host` | The public host of the agent, behind Caddy |
| `--port` | The loopback port, 7990 by default |
| `--user` | The owner's user id, `admin` (the built-in Administrator) by default |
| `--project-hosts` | The endpoint host of each new project: `{id}` or `{name}` in it, such as `{id}.p.example.com` |

## agent.json and agent.sqlite3

| What | Where |
| --- | --- |
| The agent id, host, port, owner user id, the sign-in modes that are on, keys, `project_hosts`, `sources` | `agent.json` |
| The owner account: password hash, two-step secret, sessions; MCP clients; the operation log | `agent.sqlite3` and its side files |
| The secret that seals two-step secrets | `agent-secret.key` |
| The shell's token for the running agent | `control/agent.token` (0600) |

`agent.sqlite3` keeps no list of projects that could drift.

## Projects

The agent finds its projects by scanning `<root>/projects/*/project.json`. Each one that has an endpoint
([The project endpoint](project-endpoint.md)) runs as a child of the agent: `evlet endpoint --no-link` in the project
folder, restarted after 1, 2, 5, 10, then 30 seconds when it crashes, as the endpoint restarts its instances.
Stopping the agent stops every project; there is no unit per project.

Each project gets its own range of 100 ports, kept in its `.evlet/endpoint.json` as `ports` with the agent's id: the
endpoint listens on the first port and its instances take the next ones. The first project gets 10000-10099, the
next 10100-10199. A range never changes once given.

The agent reaches a project only through the endpoint's control channel, `/_/project/*`: loopback, no proxy header,
and the project's `.evlet/control/endpoint.token`. `GET /_/project/status` answers `project_status`. Every other
caller gets 404, and the token opens no other route.

## Signing in

The agent has one account, the owner: the built-in Administrator of `agent.sqlite3`, or an admin with the user id
given to `--user`. Every tool names the permission `(Agent, 'read')`, which only the owner holds.

Sign-in modes are set in `agent.json` and changed only on the server shell; at least one must be on. In this release
the mode is the user id and password. Two-step sign-in is optional: `agent_status` warns while it is off on a public
host. MCP clients sign in through OAuth, as on an instance ([MCP clients](../guides/mcp-clients.md)).

| Command | What |
| --- | --- |
| `evlet agent password set` | Asks twice for a new password; every session ends |
| `evlet agent password reset` | Clears the password, ends every session, and prints a one-time link valid for 15 minutes that signs the owner in to choose a new one. The old password is never shown |
| `evlet agent password off` | Turns password sign-in off; refused while it is the only mode |
| `evlet agent sessions list`, `sessions revoke ID`, `sessions revoke --all` | The owner's sessions by id (a hash of the token, never the token) |
| `evlet agent link` | A one-time sign-in link, valid for 15 minutes |

The links open `/_/agent/signin` once. On a public host they work through Caddy, because only someone with the
server's shell can make one.

## The agent's tools

The tools are services of the agent at `/api/_services/<tool>` and, for MCP clients, `/_/mcp`.

| Tool | What it does |
| --- | --- |
| `agent_status` | The agent id, host, sign-in modes, Evlet version, disk, memory and load, isolation, and each project with its id, mode, endpoint host, port range and state; `warnings` says what to fix |
| `operation_log`, `operation_status` | The agent's operations, newest first; one with its output |

No tool reads project files or instance records, runs a shell, adds a credential or changes how people sign in.

`evlet agent status` prints `agent_status` from the running agent through its control route
(`/_/agent/control/status`: loopback, no proxy, `control/agent.token`), or the same facts from the files when the
agent is not running.

## Remove the agent

`evlet agent remove` uninstalls the unit and Caddy site (shown first, run with `--apply`) and moves `agent.json`,
`agent.sqlite3` with its side files, the keys and `deploy/` into `<root>/evlet-archives/agent-<id>/`. Projects are
not touched: it refuses while projects run under the agent, unless `--stop-projects` is given, and it prints how to
run each project on its own again (`evlet setup --endpoint --endpoint-host HOSTNAME`). In development, stop
`evlet agent` first.

## Security boundaries

- **One owner per server.** Every project under one agent runs as the same Unix user (`isolation: shared-user`), so
  a project's app code can read another project's files. That is fine on a dedicated server and for Evlet's own
  catalog apps. Do not put two customers' own code on one server.
- The agent listens on loopback only, behind Caddy, and trusts the client address only from Caddy on loopback.
- Credentials are changed only on the server shell. Whoever has the shell has every project's files anyway.
