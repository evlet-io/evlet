# Accounts and sessions

Every instance has a built-in System Administrator (username `admin`) with no password, and
there is no default password. Set one with `evlet users set-password NAME admin`; under
`evlet dev` and `evlet playground` a one-time sign-in link opens "Set your password" instead
([development sign-in links](../reference/cli.md#development-sign-in-links)). Administrators add
accounts, change roles and disable accounts in Controls ([access](../guides/controls.md#access)).
The last active administrator cannot be disabled or demoted.

The three standard roles:

- **Admin:** record access and account administration.
- **Editor:** record access, including child rows, actions, and attachments.
- **Viewer:** read access, including attachment downloads.

Passwords have 15 to 128 characters by default; `Security(password_min=...)` in the instance's
`config.py` sets the minimum (1 to 64), and Controls can change it for everyone but admins
([instance configuration](../reference/instance-config.md)). The standard-library scrypt hash uses
a random 16-byte salt, N=131072, r=8, and p=1. These parameters follow the
[OWASP password-storage guidance](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html).

Sessions default to 12 hours; `Security` and Controls configure the applicable limit. Cookies are HttpOnly, SameSite=Strict, and Secure by
default. The Playground explicitly permits insecure cookies only for its loopback
HTTP origins. The database stores a SHA-256 session-token digest. Logout, password
changes, role changes, and disabling an account invalidate the affected sessions.
Sign-in attempts default to five per client-network and username pair in 15
minutes (configurable through `Security` and Controls), with a broader 100-attempt network cap. Routable IPv6 clients share their /64 prefix; IPv4 clients reached through a
dual-stack socket keep their own address, and loopback or link-local addresses are
never merged.
Success clears only that account's pair counter, not the network cap or other users'
counters. Password hashing admits at most two concurrent operations per process;
excess work gets HTTP 503 without waiting for a hashing slot, and a busy response
is not counted as a sign-in attempt. Proxy forwarding headers are not
trusted unless explicitly listed in `trusted_proxies`. Two-step sign-in, backup codes and
recent verification for sensitive Controls changes are implemented; see [Controls](../guides/controls.md)
and [two-step sign-in](../guides/two-step-sign-in.md). Company sign-in through OIDC is optional
([OIDC](../guides/oidc-sign-in.md)); email recovery and a shared cross-tenant account directory
are not provided.

Use exact origins when configuring authentication:

```python
from evlet import Application, LocalAuth

auth = LocalAuth(database, origins=('https://app.example.com',))
app = Application(database, auth=auth)
```

The ASGI lifespan initializes account and attachment tables after the application
schema passes validation. Python `auth.create_user(username=..., password=...,
role='admin')` can provision an account after initialization. `auth.update_user(id,
{'password': ...})` supports a trusted local recovery command. Read passwords with
`getpass`; do not put real passwords in shell arguments, history, or source files.

`Application(database)` without `auth` is an unauthenticated development API.
It accepts only loopback Host names by default and rejects foreign Origins.
A trusted development deployment can pass explicit Host header values, for example
`Application(database, hosts=('dev.example.test',))`; this does not enable
authentication or make the API suitable for public access.
Passing business features without authentication raises an error. The Playground
always configures authentication. It also passes `playground=True`, which only changes
the sign-in and sidebar labels. `GET /api/auth/session` reports it as
`application.playground`. Other applications leave it at the default `False`. Direct Python database sessions are trusted and
do not apply HTTP permissions.

## HTTP access

- `GET /api/auth/session` returns the signed-in user and CSRF token, or `user: null`.
- `POST /api/auth/setup` creates the first local administrator when explicitly enabled. Instances enable it only under `evlet dev` on loopback; under `evlet serve` use `evlet users set-password`.
- `POST /api/auth/login` accepts username/password and issues a new session cookie.
- `POST /api/auth/logout` revokes the current session.
- Admin-only `GET/POST /api/auth/users` lists or creates accounts. Lists return
  items, total, offset, and limit; use `?offset=100` for the next page of 100.
- Admin-only `PATCH /api/auth/users/{id}` accepts role, active, or password.

All API routes except session discovery, setup, and login require a session. Health
is public and returns no record data. Mutations require `X-Evlet-Request: 1`, and
authenticated mutations also require `X-CSRF-Token` from session discovery or login.
The server checks Host and Origin against its configured origins, rejects cross-site
requests (`Sec-Fetch-Site: cross-site`), and does not enable CORS. The one cross-site
request it accepts is a top-level page load: a link to a browser page (not `/api/`, `/_/`
or `/_dev/`) opened from another site, an email or a search result, sent as `GET` or
`HEAD` with `Sec-Fetch-Mode: navigate` and `Sec-Fetch-Dest: document` (or no
`Sec-Fetch-Dest`). It returns only the page shell. Frames, fetches, form posts and every
other method stay rejected, and the page's own `/api` calls are same-origin. The
`SameSite=Strict` session cookie doesn't come with that first page load; the page then
asks `/api/auth/session` with it, and a page that needs a session on the server, such as
Controls, sends the visitor to `/login?next=...`, which returns them to the page once the
session is found or they sign in. This follows the
[OWASP CSRF guidance](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html)
for custom headers, session-bound tokens, and cookie protections.

The local example permits localhost and 127.0.0.1 on ports 8000, 5173, and 4173.
Do not treat these development settings as a deployment configuration.

