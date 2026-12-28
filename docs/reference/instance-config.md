# Instance configuration

```text
instances/acme/
  config.py
  routes.py        (optional)
  apps.lock
  data/database.sqlite3
  data/backups/
  files/private/
  custom_apps/     (apps of this instance alone, when it has any)
  secret.key       (URL-safe base64 keys, mode 0600; created when a secret is first kept)
```

Creation writes only `config.py` and an empty `apps.lock`. The database and private
files are created when needed. Public files and log directories are reserved for
future use; they are not exposed automatically. Process logs go to the terminal
or the configured process supervisor. An instance owns its accounts, sessions,
records, attachments, jobs, schedules, events and migration history. Several apps
share those services inside one instance. Different instances have separate
SQLite databases and bound private-file directories.

```python
from evlet import Instance

instance = Instance(name="acme", domain=None, timezone="UTC")
```

`routes.py` is optional trusted Python that moves app frontends, sets the primary
host and sub-hosts, and moves Docs or turns them on or off. It must be a regular file inside the instance folder,
not a symbolic link. Without it every frontend mounts at its default path and the
URLs are unchanged. Docs are on in development and off once a domain or primary host
is set. See [Frontends and routing](../concepts/routing.md).

Behind a reverse proxy, set `trusted_proxies=("127.0.0.1", "::1")` (addresses or
CIDR ranges) so client addresses come from `X-Forwarded-For`. It is empty by default.

`custom_apps` says whether admins may create, install and change the instance's [custom apps](../guides/custom-apps.md)
through its MCP: `True`, `False`, or `None` (the default: in development only). Shared hosting refuses custom apps
for now, whatever it says.

Next to `instance`, config.py sets the sign-in rules. `evlet instance` writes them with their defaults and a
short comment:

```python
security = Security(password_min=15, admin_two_step=True, two_step=False, admin_sign_in=False)
```

- `password_min`: 1 to 64 characters (15). 1 means no rule: even "1" is a password.
- `admin_two_step`: admins, the built-in Administrator too, must use two-step sign-in (on).
- `two_step`: everyone else must use it too (off). Controls can turn it on or off.
- `admin_sign_in`: the sign-in page opens with the username `admin` filled in (off).
- `session_hours` 1 to 168 (12) and `lockout` 3 to 50 failed sign-ins (5) for one username before it is locked for 15 minutes.

Admins always follow config.py. Controls can change the password minimum and two-step sign-in
for everyone else in either direction, and can only shorten sessions and the lockout
([security rules](../guides/controls-models.md#security-rules)). A `config.py` without `security` uses the defaults.

`database` and `storage` are reserved and optional. They default to `"sqlite"` and
`"local"`, the only values accepted today. New `config.py` files leave them out.
Older files that set them to those values keep working.

The CLI supports SQLite/local storage. Tenant routing, S3 and other framework APIs
remain available through explicit Python configuration. Do not point the new installer at an existing unmanaged database.
It will reject it rather than adopt it. Existing Playground data stays in place.

`evlet serve` never prints sign-in links. While the built-in Administrator has no password
it prints `The built-in Administrator has no password yet. Set one with: evlet users set-password
acme admin` at start.

For a conventional deployment, provision the administrator locally first, then
set `domain="app.example.com"`. This selects that exact HTTPS origin, secure
cookies and disables browser administrator setup. Terminate TLS with a reverse
proxy and manage the process through normal infrastructure. A non-loopback bind
requires a configured domain. The CLI does not configure DNS, TLS, system services,
proxy trust or public deployment. This is not a production-readiness claim.

