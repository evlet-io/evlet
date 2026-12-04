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
endpoint listens on the first port and its instances take the next ones. The first project gets 10000-10099 (`first_project_port` in `agent.json` moves it), the
next 10100-10199. A range never changes once given.

The agent reaches a project only through the endpoint's control channel, `/_/project/*`: loopback, no proxy header,
and the project's `.evlet/control/endpoint.token`. `GET /_/project/status` answers `project_status`. Every other
caller gets 404, and the token opens no other route.

## Caddy

Caddy takes one on-demand TLS `ask` URL and one admin API. On a server with an agent, both belong to the agent, and
the agent is the only process that writes Caddy's running config.

**The global options.** `evlet agent setup --host` writes `deploy/evlet-global.caddy` and installs it on the first
line of the Caddyfile:

```text
{
	admin unix//run/evlet/caddy-admin.sock|0660
	on_demand_tls {
		ask http://127.0.0.1:7990/_/tls-allowed
	}
	servers :443 {
		strict_sni_host on
	}
}
```

The admin API listens on a Unix socket, not on `localhost:2019`, so no other process on the server can change
Caddy's config. `/etc/tmpfiles.d/evlet-agent.conf` makes `/run/evlet` (owned by Caddy, group of the agent's user,
setgid) at every boot, so only Caddy and the agent's user can open the socket. It needs Caddy 2.7 or newer for the
socket's file mode. `caddy_admin` in `agent.json` changes the address (a `unix//PATH` or a loopback `http://` URL;
`null` turns Caddy off for the agent).

**Each project's routes go through the agent.** A project endpoint under an agent builds the same two objects it
pushes on its own ([Caddy](project-endpoint.md#caddy)): `evlet-<project id>` with its instances' hosts and
`evlet-<project id>-tls`. It sends them to the agent at `POST /_/agent/project/caddy` (loopback, no proxy header, the
project's own control token, which the agent reads from the project folder). The agent pushes them only when:

- the ids are that project's;
- every hostname belongs to that project: not the agent's host, not another project's endpoint host, and not a host
  another project's route already holds (the first project to claim a host keeps it);
- every upstream is `127.0.0.1` on a port in that project's range;
- the route holds only the handlers Evlet builds (`subroute`, `headers`, `static_response`, `reverse_proxy` without
  options), so a project cannot add a file server or a proxy to elsewhere;
- no other project has the same project id (a copied project needs a new one).

A refusal answers 409 with the reason, is logged by the agent (`Refused the Caddy routes of project ...`), and shows
in the project's `project_status` (`caddy.state: failed`); Caddy keeps what it had.

**The projects' endpoint hosts.** The agent keeps one object of its own, `evlet-agent-<agent id>`, that routes each
running project's endpoint host to its endpoint port. A project under an agent has no unit and no Caddy file: `evlet
setup --endpoint --endpoint-host` there only records the host.

**The one ask.** `GET /_/tls-allowed?domain=HOST` on the agent answers 200 for the agent's host, for each project's
endpoint host, and for a host that a running project endpoint allows at its own `/_/tls-allowed` and that no other
project holds; 404 otherwise, and to anyone but this machine.

`agent_status` shows `caddy`: the admin address, the state of the last push, and the hosts each project holds.

## Shared hosting

`evlet agent setup --hosting shared` (`"hosting": "shared"` in `agent.json`) puts the whole server in shared-hosting
mode ([Shared hosting](production.md#shared-hosting)): the agent writes `"hosting": "shared"` into every project's
`project.json`, including projects it creates, and starts each endpoint with `EVLET_SHARED_HOSTING=1`, which its
instances inherit. `standard`, the default, leaves each project's own setting as it is. `agent_status` shows the
server's mode and each project's.

## Signing in

The agent has one account, the owner: the built-in Administrator of `agent.sqlite3`, or an admin with the user id
given to `--user`. Every tool names the permission `(Agent, 'read')`, which only the owner holds.

Sign-in modes are set in `agent.json` and changed only on the server shell; any combination may be on, and at least
one must be: the user id and password, API tokens, and signing keys (Evlet Cloud). Two-step sign-in is optional: `agent_status` warns while it is off on a public
host. MCP clients sign in through OAuth, as on an instance ([MCP clients](../guides/mcp-clients.md)).

| Command | What |
| --- | --- |
| `evlet agent password set` | Asks twice for a new password; every session ends |
| `evlet agent password reset` | Clears the password, ends every session, and prints a one-time link valid for 15 minutes that signs the owner in to choose a new one. The old password is never shown |
| `evlet agent password off` | Turns password sign-in off; refused while it is the only mode |
| `evlet agent sessions list`, `sessions revoke ID`, `sessions revoke --all` | The owner's sessions by id (a hash of the token, never the token) |
| `evlet agent link` | A one-time sign-in link, valid for 15 minutes |

| `evlet agent token create --label ci [--expires 90d]` | An API token, shown once; turns tokens on |
| `evlet agent token list`, `token revoke ID` | Tokens by id, label, prefix, expiry and last use; never the token |
| `evlet agent keys add ed25519:... [--label L]`, `keys list`, `keys revoke ID` | The public keys whose signed requests the agent accepts; turns keys on. Every project of the agent gets the same list |

The links open `/_/agent/signin` once. On a public host they work through Caddy, because only someone with the
server's shell can make one.

### API tokens

A token is one of the framework's API keys ([API keys](../guides/api-keys.md)) of the owner, `evk_...`, sent as
`Authorization: Bearer evk_...` on `/api/_services/*` and `/_/mcp`. Only its SHA-256 is stored, with its label,
creation time, expiry and last use. Revoking takes effect on the next request, and an expired token is refused. A token
never opens the desk; tokens are for scripts. With tokens off in `agent.json`, every token is refused.

### Signed requests

Evlet Cloud keeps an Ed25519 private key; the server knows only the public key, written `ed25519:` followed by the
base64url of its 32 bytes. The command line carries no secret: `evlet agent setup --pub-key ed25519:...` (key mode,
no password asked) or `evlet agent keys add`. `agent.json` lists the keys as `{id, label, key, added}`, so a key can be
rotated.

Every request from Cloud carries `Authorization: EvletSig <compact JWS>`, signed with EdDSA:

| Claim | Meaning |
| --- | --- |
| `kid` (header) | which listed key signed it |
| `aud` | the agent id, or a project id for a call to that project's endpoint |
| `htm`, `htu` | the method and the full URL, which must match this request |
| `bh` | the base64url SHA-256 of the body (of an empty body for GET) |
| `iat`, `exp` | at most 60 seconds apart; 30 seconds of clock skew are allowed |
| `jti` | random; remembered until `exp`, and a repeat is refused |

Any failure answers 401 `Unauthorized` with no detail and writes one log line with the reason (`evlet.signing`). The
same check guards `/api/_services/*`, `/_/mcp` and `/api/_tools/*`. A signed call runs as the owner with the Tool
Engine origin `cloud` ([The Tool log](../reference/tools.md#the-tool-log)): `/api/_services/<tool>` goes through
`call_service`, so the Tool Engine's approvals apply. Cloud answers an approval of its own calls
(`/api/_tools/approvals/<id>`) on the owner's behalf, only after the person in Cloud has confirmed.

`GET /_/agent/identity`, signed calls only, answers the agent id, its own public key, the Evlet version and the host.
`evlet agent setup` makes that key pair: the private key is `agent.key` (0600). Cloud pins the public key on its first
call; the agent signs its own calls to Cloud with the same format.

**Keys flow down.** The agent writes its trusted keys into each project's `.evlet/endpoint.json` (`trusted_keys`) when
it starts and whenever `evlet agent keys add|revoke` runs. The project endpoint then accepts the same signed requests,
with `aud` the project id, as its owner.

### What can change credentials

| Action | Server shell | Agent API and MCP |
| --- | --- | --- |
| Set or reset the password, turn a mode on or off | yes | no |
| Create a token, add a key | yes | no |
| Revoke a token, key or session | yes | yes: `credential_revoke` (it only removes access) |
| Remove the agent | yes | no |

## The agent's tools

The tools are services of the agent at `/api/_services/<tool>` and, for MCP clients, `/_/mcp`.

| Tool | What it does |
| --- | --- |
| `agent_status` | The agent id, host, sign-in modes, Evlet version, disk, memory and load, isolation, and each project with its id, mode, endpoint host, port range and state; `warnings` says what to fix |
| `operation_log`, `operation_status` | The agent's operations, newest first; one with its output |
| `credentials_list` | The modes that are on, and the tokens, keys and sessions by id and label; never a secret |
| `credential_revoke` | Revokes a token, key or session by id |
| `project_create` | `name`; `source`, `blank` or a Git URL under the `sources` in `agent.json`; `apps`, more such URLs, comma-separated; `instance`, a first instance with the apps installed. It runs `evlet setup` under `<root>/projects/`, turns the endpoint on with its host from `project_hosts`, copies `sources` into the project's `project.json`, gives it a port range and the trusted keys, and starts it. The project id and endpoint URL are in the operation's output |
| `project_start`, `project_stop`, `project_restart` | The project's endpoint child, and through it its instances. A stopped project stays stopped when the agent restarts (`stopped` in its `.evlet/endpoint.json`) until `project_start` |
| `archives_list` | The server's archives, as `evlet archives` lists them ([Archives](archives.md)), from `<root>/evlet-archives/` |
| `project_archive` | Stops the project's endpoint and its instances, takes a final backup of each, removes its routes from Caddy and moves the whole project into the archives. Nothing is deleted. Always asks |
| `project_unarchive` | Moves an archived project back under `projects/` by its archive id, rebuilds its environment and starts it with the same ids; refused while the same id is live. Always asks |
| `evlet_versions` | The agent's Evlet, the newest it may take within its minor, and each project's Evlet |
| `agent_upgrade_plan`, `agent_upgrade` | Evlet in the agent's own environment; the agent restarts on it, and its project endpoints restart with it and keep their own Evlet. Projects upgrade through their own `evlet_upgrade`. Both always ask |

Long tools start an operation and answer `{"operation": id}`; follow it with `operation_status`. One runs at a time.
App code never runs in the agent's process: `project_create` fetches, builds and installs apps with `evlet` commands
in the new project's own environment. `template:<name>` sources are not available yet.

**Approvals.** A tool that changes something goes through the Tool Engine's approvals for MCP clients and for Evlet
Cloud. `project_archive`, `project_unarchive`, `agent_upgrade_plan` and `agent_upgrade` always ask, whatever `never_ask` in
`agent.json` says; every other
tool may be listed there to skip the approval.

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
- The uglified Cloud host name is not a security control; the signature is. After `evlet agent remove`, nothing is
  left to accept a signed request.
