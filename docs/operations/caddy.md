# Serve an instance behind Caddy

This is a minimal manual setup for one instance on one Linux server. It assumes
a project at `/srv/evlet` made with `evlet setup`, an installed instance `acme`,
and a system user `evlet` that owns the project. Create the administrator while
`domain` is still `None`, then set `domain="app.example.com"` in
`instances/acme/config.py`.

Keep the server on loopback. Caddy is the only public listener. `evlet serve` bound beyond
loopback (`--host 0.0.0.0`) speaks plain HTTP and prints a warning at startup: passwords,
cookies and two-step secrets would cross the network unencrypted. Use it only when an HTTPS proxy
in front is the only way in, or pass `--ssl-certfile` and `--ssl-keyfile` to serve HTTPS
directly. `::1` counts as loopback like `127.0.0.1`. Save this as
`/etc/systemd/system/evlet-acme.service`:

```ini
[Unit]
Description=Evlet instance acme
After=network.target

[Service]
User=evlet
Group=evlet
WorkingDirectory=/srv/evlet
ExecStart=/srv/evlet/.venv/bin/python -P -m evlet serve acme --jobs --project /srv/evlet --host 127.0.0.1 --port 8000
Restart=on-failure
UMask=0077
EnvironmentFile=-/etc/evlet/acme.env
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ProtectHome=read-only
ReadWritePaths=/srv/evlet/instances/acme

[Install]
WantedBy=multi-user.target
```

The unit that `evlet setup --host` and `evlet proxy` write carries the same sandboxing
(`ProtectHome` only when the project is outside `/home`), and their Caddy and nginx sites
send `Strict-Transport-Security: max-age=31536000`. Create the instance before you enable the unit:
systemd refuses to start it when a `ReadWritePaths` directory does not exist. With `ProtectHome`, the
service account's home is read-only, so a cache an app writes there (such as WeasyPrint's font cache in
`~/.cache`) only logs warnings.

`--jobs` runs the short-task queue inside this one process. Run
only one process per instance. Add this site to `/etc/caddy/Caddyfile`:

```text
app.example.com {
    @internal {
        path /_/*
        not path /_/mcp /_/oauth/authorize /_/oauth/token /_/oauth/register /_/oauth/revoke /_/mail/callback /_/mail/continue.js
    }
    respond @internal 404
    reverse_proxy 127.0.0.1:8000
}
```

`evlet proxy acme --caddy` prints this block for your hosts, after a global options block
that turns on `strict_sni_host`. Put that block first in `/etc/caddy/Caddyfile`, or add its
`servers :443 { strict_sni_host on }` lines to the global options block you have.

With a [project endpoint](project-endpoint.md#caddy), skip the block per instance: `evlet proxy --endpoint --caddy`
prints the one-time global options (the admin API on loopback and the endpoint's one on-demand TLS `ask`), and the
endpoint adds every instance's hosts to Caddy through the admin API itself. `evlet proxy NAME --caddy` still prints
an instance's own file, with a note on stderr.

Caddy obtains the certificate and passes the original Host header, which must
match `domain`. Then run:

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now evlet-acme
sudo systemctl reload caddy
```

To apply app changes, stop the service, run `evlet migrate acme --trust` as the
`evlet` user, then start it again. The server does not read forwarded headers,
so every request appears to come from `127.0.0.1`. Login rate limits therefore
count all clients together. Back up `instances/acme/` while the service is
stopped. For several customers routed by Host, see
[Tenants and single-server deployment](tenancy.md).

