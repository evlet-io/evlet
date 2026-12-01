# Serve a site on a domain

```sh
evlet setup myproject --app notes --instance acme --host erp.example.com
```

Run it on the Linux server as the user that will run the service, not as root.
After installing the apps it:

1. Asks in the terminal for a password for the built-in Administrator (twice, not
   shown). A site on a domain cannot set its first password in the browser, so this
   happens here, with the admin password rule from config.py. It is audited as `cli` and
   skipped when an account can already sign in.
2. Sets `domain="erp.example.com"` and `trusted_proxies=("127.0.0.1", "::1")` in
   `instances/acme/config.py`. If you edited that file, it stops and asks you to set
   the domain yourself.
3. Writes `deploy/evlet-acme.caddy` (the `evlet proxy acme --caddy` output) and
   `deploy/evlet-acme.service`, a systemd unit like the one below that runs
   `evlet serve acme --jobs` on 127.0.0.1. Caddy is the only public listener.
4. Checks DNS like `evlet proxy acme --check`. `--ip` is never required. A host that
   resolves to an address of this server passes. Behind NAT, as on most cloud servers,
   the server sees only a private address, so a host that points at a public address
   gets one warning line, such as `erp.example.com points at 84.12.169.35. If that is
   not this server, fix its A record. Ports 80 and 443 must be open.`, and setup goes on;
   Caddy keeps retrying the certificate. It stops only when the host has no A or AAAA
   record, or points only at private addresses while this server has a public one.
   `--ip` names this server's public address when you want an exact match. Once a
   check passes with it, the address is kept in `deploy/server.json` and used by later
   runs; a new `--ip` replaces it.
5. Prints the privileged steps: copy the two files into `/etc/systemd/system/`
   and `/etc/caddy/`, copy `deploy/evlet-global.caddy` to `/etc/caddy/`, add an `import`
   line for the site to the end of `/etc/caddy/Caddyfile` and one for the global options
   to its first line, then `systemctl daemon-reload`, `systemctl enable --now evlet-acme` and
   `systemctl reload caddy`, each with `sudo`.

`deploy/evlet-global.caddy` holds Caddy's global options, which turn on `strict_sni_host`
so that Caddy refuses a request whose `Host` differs from the TLS server name. Caddy reads
global options only from the first block of the Caddyfile, so this file is imported on line 1
and the site file has none. If your Caddyfile already starts with a global options block of its
own, `--apply` stops and asks you to add these lines inside it:

```text
	servers :443 {
		strict_sni_host on
	}
```

Review the two files, then run those steps yourself, or run the same command again
with `--apply`. Every run writes both files again from the current Evlet. When the copy
in `/etc/caddy/` or `/etc/systemd/system/` differs, it says the copy is out of date, and
`--apply` installs the new one and reloads Caddy. When the unit changed, it also restarts
the service. After Caddy reloads, `--apply` asks
`https://erp.example.com/.well-known/oauth-protected-resource` a few times over about half
a minute and prints whether the site answers. This is information only: while Caddy is
still getting the certificate it says so and the command still succeeds. `--apply` shows each step before running it, and `sudo` asks for
your password; nothing runs with `sudo` without it. Caddy must already be installed;
Evlet does not install it. `--dev` and `--host` cannot be combined: development
servers and sign-in links stay on loopback. This prepares a single-server site; it
does not make Evlet production ready.

The Caddy site refuses `/_/*` from outside except the routes MCP clients and mailbox
sign-in need: `/_/mcp`, `/_/oauth/authorize`, `/_/oauth/token`, `/_/oauth/register`,
`/_/oauth/revoke`, `/_/mail/callback` and `/_/mail/continue.js`
([Several instances behind a proxy](proxy.md)). An older site file refuses all of `/_/*`, so remote MCP gets 404. To update such a
site, as the service user:

```sh
sudo systemctl stop evlet-acme
myproject/.venv/bin/python -m pip install -U evlet
evlet migrate acme --project myproject
evlet setup myproject --app notes --instance acme --host erp.example.com --apply
```

The last step writes the new Caddy site, installs it, reloads Caddy and starts the
service again.

`evlet serve` logs one warning line at start-up while the installed
`/etc/caddy/evlet-acme.caddy` still blocks one of those routes. It only reads that file;
nothing outside `--apply` changes `/etc` or calls `sudo`. Controls, AI, MCP has a
**Check** button that tests the public address from the server.

## Serve a website on its own host

A static or server frontend can have its own host, such as a public website on
`www.example.com` next to the ERP on `erp.example.com`:

```sh
evlet host add acme www.example.com --root site.www
evlet host add acme www.example.com --root site.www --apply
```

`host add` refuses a host that is not a public lowercase name, the primary host, or a root
that is not a static or server frontend of an installed app. The instance needs a domain. Then:

1. It checks the host's DNS like `evlet proxy --check` (with `--ip` or the address saved in
   `deploy/server.json`). When the check fails, nothing is changed.
2. It adds `Host("www.example.com", root="site.www")` to `hosts` in `instances/acme/routes.py`,
   creating the file if needed, and checks that the instance still starts with it. It edits only a
   `hosts = (...)` tuple of `Host(...)` entries without comments; when `routes.py` sets `hosts` any
   other way, it changes nothing and prints the line to add yourself.
3. It writes `deploy/evlet-acme.caddy`, the service unit and `deploy/evlet-global.caddy` again,
   keeping the port of the unit in `deploy/` (or `--port`).
4. It prints the same `sudo` steps as `evlet setup --host`, plus a restart of the service, since the
   instance reads `routes.py` when it starts. `--apply` runs them, each shown first.

`host remove` takes a host out of `routes.py` and rewrites the Caddy file the same way. `host list`
prints the primary host and each sub-host with its root frontend and sign-in realm.

`--live` keeps the host as data instead of in `routes.py`: no restart, and the running instance
serves it within a second once its DNS check passes. `host check`, `host disable` and
`host enable` manage such hosts ([Hosts from data](../guides/hosts-and-realms.md#hosts-from-data)).

With Caddy's on-demand TLS ([Many instances on one server](proxy.md#many-instances-on-one-server)) no Caddy file
changes: Caddy asks the instance before it gets a certificate. Then only `routes.py` and a restart
are needed (or `--live`, with neither):

```sh
evlet host add acme www.example.com --root site.www --routes-only
evlet restart acme
```

## Restart a site safely

On a server set up with `evlet setup --host --apply`, restart an instance with:

```sh
evlet restart acme
```

While a [project endpoint](project-endpoint.md#evlet-restart-and-evlet-upgrade) runs the instances, `evlet restart
NAME` and `evlet upgrade` ask it to restart or upgrade them instead (no `sudo`) and print its operation's output;
`--check` and `--service` still use systemd.

Run it on the server as the service user, inside the project or with `--project`. It
checks the instance first, so a working site is never restarted into a broken one. Each
check prints one line, `ok` or the problem in plain words:

- **Instance**: the instance exists, and `config.py` and `routes.py` load.
- **Apps**: the installed apps match `apps.lock` and import.
- **Routes**: the instance builds the way `evlet serve` builds it, so its route table resolves.
- **Migrations**: no Evlet framework or app migration is pending. If one is, it stops with
  `Run evlet migrate acme first`. It never migrates by itself.
- **Service**: the unit `/etc/systemd/system/evlet-acme.service` exists and runs
  `evlet serve acme` for this project. The port comes from its `--port` (8000 when it has none).

All checks only read, and the running service keeps going while they run. When one fails,
the command stops with exit status 1 and restarts nothing. When they all pass, it asks
`Restart evlet-acme now?`, shows `sudo systemctl restart evlet-acme` and runs it; `sudo`
may ask for your password. Then it waits up to 30 seconds for the unit's port to answer, such as
`http://127.0.0.1:8010/health`, sending the instance's domain as the `Host` header,
and prints `acme is back up at https://erp.example.com`. If the site does not answer in
time, it prints the last 20 lines of `journalctl -u evlet-acme` and exits with status 1.

A refusal looks like this:

```text
Instance: ok
Apps: ok (notes 0.1.0)
Routes: ok (primary host erp.example.com)
Migrations: pending: 0010_split_files. Run evlet migrate acme first
Service: ok (/etc/systemd/system/evlet-acme.service, port 8010)
Checks failed. evlet-acme was not restarted and keeps running as it was.
```

Options:

- `--check` runs the checks only and restarts nothing.
- `--yes` restarts without asking. Without a terminal, such as in a script, the command
  refuses unless `--yes` is given.
- `--service NAME` restarts another unit, for one you installed by hand. It must still run
  `evlet serve` for this instance.
- `--timeout SECONDS` waits longer or shorter for `/health` (default 30).

On a machine without systemd, such as a Mac, or for an instance with no unit, the Service
check says so and nothing is restarted. Stop the server and start it again with
`evlet serve acme` instead. `evlet dev` reloads by itself. A unit that does not run
`evlet serve` is not Evlet's: restart it by hand with `sudo systemctl restart NAME`.

