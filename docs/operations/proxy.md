# Several instances behind a proxy

`evlet proxy acme --caddy` (or `--nginx`) prints a reverse proxy configuration for
the instance's primary host and sub-hosts, forwarding to `127.0.0.1:<port>`. It
answers 404 for `/controls*` and `/docs*` on portal sub-hosts, as the instance does (a
public host leaves them to the instance, which answers with the site's own page), and for
`/_/*` on every host except the framework routes that must reach the internet:

| Path | Used by |
|---|---|
| `/_/mcp` | Remote MCP clients, such as a Claude custom connector |
| `/_/oauth/authorize`, `/_/oauth/token`, `/_/oauth/register`, `/_/oauth/revoke` | MCP client sign-in (OAuth 2.1) |
| `/_/mail/callback`, `/_/mail/continue.js` | The return from a personal mailbox sign-in |

Every other `/_/` path, such as the on-demand TLS check `/_/tls-allowed`, is for local
callers only. The list is `evlet.app.PUBLIC_PATHS`; a test fails if the framework serves a
`/_/` path that is in neither group. `/.well-known/` passes like any other path. Its first lines give the exact `trusted_proxies` line to add to
`Instance(...)`, unless the instance already trusts `127.0.0.1` and `::1`; with
`--write` the line is printed on the terminal as well.

```text
# Evlet reads client addresses from X-Forwarded-For only from trusted proxies. Add this line to Instance(...)
# in instances/acme/config.py, then restart Evlet:
#     trusted_proxies=("127.0.0.1", "::1"),

{
	servers :443 {
		strict_sni_host on
	}
}

erp.acme.com {
	@internal {
		path /_/*
		not path /_/mcp /_/oauth/authorize /_/oauth/token /_/oauth/register /_/oauth/revoke /_/mail/callback /_/mail/continue.js
	}
	respond @internal 404
	reverse_proxy 127.0.0.1:8000
}

portal.acme.com {
	@internal {
		path /_/*
		not path /_/mcp /_/oauth/authorize /_/oauth/token /_/oauth/register /_/oauth/revoke /_/mail/callback /_/mail/continue.js
	}
	respond @internal 404
	@primary_only path_regexp (?i)^/(controls|docs)(/|$)
	respond @primary_only 404
	reverse_proxy 127.0.0.1:8000
}
```

- The global options block at the top turns on Caddy's `strict_sni_host`: a request whose
  `Host` header differs from the TLS server name (SNI) is refused, so a visitor can't reach one
  host through another host's connection. Caddy reads global options only from the first block
  of the Caddyfile. Use the output as the whole Caddyfile, or move those lines into the global
  options block you have. `evlet setup --apply` and `evlet host add --apply` install them as
  `/etc/caddy/evlet-global.caddy`, imported on the Caddyfile's first line
  ([Serve a site on a domain](deploy.md)). The nginx output answers such a
  request with 421 (`if ($ssl_server_name != $host) { return 421; }`).
- `--write PATH` writes it to that file. Without it nothing is written, and the
  command never reloads Caddy or nginx; review the file and reload it yourself.
- `--check` resolves each host's A and AAAA records and compares them with this server's
  addresses, found from its outgoing address or given with `--ip`. A match is `points here`.
  Behind NAT the server sees only private addresses, so a public record is `may point here`
  with a warning line to check the A record and ports 80 and 443. It exits with status 1
  only for a host with no record (`no A or AAAA record`), or with only private records while
  this server has a public address (`points elsewhere`). Controls, Routing shows the same.
- `--write` creates the file with mode 0644; it holds no secrets.
- The nginx output expects certificates under `/etc/letsencrypt/live/<host>/`, and keeps
  connections open for an hour so the event stream works. Each public `/_/` path has its own
  `location =` block before `location ^~ /_/ { return 404; }`, with the same proxy settings and
  `client_max_body_size 128k` (Evlet reads at most 64 KiB there).
- An older site file that refuses every `/_/` path makes remote MCP and mailbox sign-in
  get 404. Write the file again and reload the proxy. A site made with
  `evlet setup --host` updates with the same command and `--apply`
  ([Serve a site on a domain](deploy.md)).

## Many instances on one server

Caddy can get certificates on demand instead of listing every host. Each instance
answers `GET /_/tls-allowed?domain=<host>` from its route table: 200 for its own hosts,
404 otherwise. It answers only when the client address is on this machine, so Caddy
asks it directly at `127.0.0.1:<port>`; the `evlet proxy` output also refuses it
from outside, because a proxied request arrives from the loopback address too.

```text
{
	on_demand_tls {
		ask http://127.0.0.1:8000/_/tls-allowed
	}
}

https:// {
	tls {
		on_demand
	}
	reverse_proxy 127.0.0.1:8000
}
```

With on-demand TLS, adding a host needs no Caddy change: run
`evlet host add acme www.acme.com --root site.www --live`, which keeps the host as data and needs no
restart ([Hosts from data](../guides/hosts-and-realms.md#hosts-from-data)), or `--routes-only`, which only edits `routes.py`, then
restart the instance. Caddy asks `/_/tls-allowed` on the first visit and gets the certificate then;
a host from data gets 200 there only once it is active.
Add the `strict_sni_host` global option to this Caddyfile too.

Caddy takes one `ask` URL, so with several instances on different ports, keep one site
block per instance (the `evlet proxy` output), or give the project an endpoint: it answers the one
ask for every instance and adds each instance's hosts to Caddy through its admin API
([Caddy](project-endpoint.md#caddy)). For that, each instance also answers
`GET /_/manage/hosts/served` on its management channel (loopback, with the instance's token;
[The management channel](project-endpoint.md#the-management-channel)) with the hosts it serves now (primary,
`routes.py` sub-hosts and active hosts from data), from the same route table as `/_/tls-allowed`; the
`evlet proxy` output refuses it from outside like every internal `/_/` path.

## Client addresses behind a proxy

Behind a reverse proxy every request comes from the proxy. Name it in `config.py`:

```python
instance = Instance(name="acme", domain="erp.acme.com", trusted_proxies=("127.0.0.1", "::1"))
```

When the connection comes from a trusted proxy, the client is the rightmost
`X-Forwarded-For` address that is not itself a trusted proxy, so addresses a client
adds on the left are ignored. Otherwise forwarded headers are ignored. It is empty by
default, and `routes.py` can't set it. The public limit, sign-in throttling, first-run
setup, the Controls allowlist and `/_/tls-allowed` use this address. Python code reads it with
`LocalAuth.client_address(scope)`, or `evlet.auth.client_address(scope, trusted_proxies)`.

Evlet never trusts a proxy on its own. When API requests carry `X-Forwarded-For` or
`Forwarded` from a peer on this machine or a private network that is not a trusted proxy,
the header is still ignored. A peer that sends 20 such requests within 10 minutes is noted:
each process counts in memory (64 peers at most, the one seen longest ago dropped first) and
writes the `evlet_forwarded_peers` table at most once every 10 minutes per peer; the table keeps
the newest 50 peers. Controls then shows each peer under **Needs attention** for a day, as its
own item with its own line, such as `trusted_proxies=("127.0.0.1",)`, and the advice to add it
only if that address is your reverse proxy: any device on the network can send these headers,
before signing in, so the lines are never merged. The item goes away as soon as the instance
trusts that address. Peers with public addresses are clients behind their own proxies and are
not noted.

Trusting `127.0.0.1` and `::1`, as `evlet setup --host` does for its local Caddy, trusts every
process on the server, not only Caddy: any local account or service (or a request forgery bug in one)
can connect to Evlet's loopback port with its own `X-Forwarded-For` and pass the Controls allowlist
or spread sign-in attempts over made-up networks. Trust loopback only while a reverse proxy on the
same server is the only way in, keep other accounts off a server that runs Evlet behind loopback
trust, and leave `trusted_proxies` empty when nothing proxies (as `evlet dev` and a plain
`evlet serve` do). A proxy on another machine should be named by its own address instead.
`evlet serve`, `evlet dev` and the project endpoint keep uvicorn's own forwarded-header handling
off (uvicorn otherwise trusts `127.0.0.1`), so only `trusted_proxies` decides. Trust in loopback
is always written explicitly: by `evlet setup --host` into `config.py`, or by you.

The Playground has a working example: `examples/playground/portal` is a static portal
served at `http://portal.localhost:8000` (and `/portal`), limited to customers and
invoices through `own_customer`.

