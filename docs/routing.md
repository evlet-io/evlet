# Frontends and routing

An instance resolves every host and path once, at start-up, into a frozen route
table. Dispatch, the allowed browser origins and `evlet routes` all read that table.
It is never cached to disk.

An instance with no `routes.py` serves the same URLs as before: the desk shell at
`/`, `/login`, `/docs`, `/app/...`, `/reports/<name>` and `/assets/...`. `/settings/accounts` redirects (301) to `/controls/users`, and `/app` alone redirects (302) to `/`, which opens the person's start page.

## Frontends

A frontend is a browser entry point. Apps register them explicitly in
`AppDefinition`, the same way they register models:

```python
# apps/crm/crm/frontends.py
from evlet import Frontend

crm = Frontend("crm", path="/crm", title="CRM")
customer_portal = Frontend("customer_portal", kind="static", dist="portal/dist",
                           path="/customer-portal", auth="portal", api=("crm.portal",))

# apps/crm/crm/hooks.py
from .frontends import crm, customer_portal
app = AppDefinition(..., frontends=(crm, customer_portal))
```

| Field | Rule |
| --- | --- |
| `name` | Lowercase identifier, unique in its app. The global id is `<app>.<name>`. |
| `kind` | `evlet`, `static` (needs `dist`, a folder inside the app package) or `server` (needs a callable `handler`). |
| `path` | The default mount path. Exactly one lowercase segment, such as `/crm`. |
| `auth` | `"desk"` (default), `"portal"` or `None` for public. `roles=(...)` narrows it. |
| `api` | API scopes the frontend may call from a sub-host. |
| `title`, `icon` | Navigation labels. |
| `csp` | Static frontends only: `{"connect-src": ("https://...",)}`. |
| `routing` | Static frontends: `"app"` (default) or `"pages"`. See below. |
| `suggested_host` | Static and server frontends: one label such as `"www"`, which `evlet install` offers as `www.<instance domain>`. |

The framework has its own frontends: `evlet.desk` at `/app` (the generated screens),
`evlet.docs` at `/docs`, `evlet.controls` at `/controls` and `evlet.settings` at
`/settings`.
Controls links back to the last app page, or `/` ([ui.md](ui.md#between-the-app-and-controls)).

How each kind is served:

- `evlet`: the desk shell under the frontend's base, `<base>/<model>`,
  `<base>/<model>/new` and `<base>/<model>/<id>`, with every model the role can read.
  `<id>` is the record's 13-character text id, such as `01hff1w8vgqwf`, in any case; a
  decimal id from an older link is served too, and the page opens the record it names. A segment
  that is neither, or a text id past 63 bits, gets the not-found page with a 404.
  Narrowing the shell to the app's own models comes later.
- `static`: files from `dist`, a folder inside the app package, copied into the build
  generation with the app source. Only html, js, css, svg, png, jpg, gif, webp, avif, ico,
  woff, woff2, json, map, txt, xml, webmanifest and pdf files are served, so `robots.txt` and
  `sitemap.xml` work; other types, dotfiles, `..` and links that leave the folder answer 404.
  With `routing="app"` (the default), any path without a file type gets `index.html`, so the
  app can route in the browser. Evlet adds `<base href="<base>/">` to `index.html` unless it
  has one, so relative asset paths work at any mount. With `routing="pages"`, see
  [Multi-page sites](#multi-page-sites). The CSP is the desk's, plus the frontend's
  `connect-src` origins.
- `server`: `handler(request)` returns a `Response(body, status=200,
  content_type="text/html; charset=utf-8")` or HTML text. It runs in the worker
  thread pool, never on the event loop. Server frontends answer GET only. `request` has
  `path` (under the base), `query` (the raw query string), `host`, `user` (or `None`)
  and `params` (the query as a dict; a repeated key keeps its last value).

Sign-in for frontends: a signed-in user whose role belongs to another realm than the
frontend's `auth` counts as signed out. A `server` frontend with `auth`, and a frontend
of any kind with `roles=(...)`, needs a matching sign-in to load: visitors who are not
signed in go to `/login` on the desk and get 401 on a portal, and other roles get 404.
`roles=` needs `auth`. A `static` or `evlet` frontend without `roles=` loads for anyone,
so it can show its own sign-in screen; its data still goes through the API checks.

Every page the framework serves gets one non-executable block in `<head>`:

```html
<script id="evlet-config" type="application/json">{"frontend":"crm.customer_portal","base":"/","api":"/api","realm":"portal","host":"portal.acme.com","docs":null,"theme":"system","version":""}</script>
```

`version` is the Evlet release once the visitor is signed in, and `""` before sign-in (on the
sign-in page, and on Docs or a frontend opened signed out), so an anonymous visitor cannot pick
out the release. The field is always present. Asset URLs carry content hashes, not the version.

Pages on a public host carry no block at all ([Public websites](#public-websites)).
The desk shell's router and API client read `base`, `docs` and `api` from it, so one
build runs at `/customer-portal` on the primary host and at `/` on a sub-host. `realm` is
the host's realm, which decides the session cookie: a portal frontend also mounted on
the primary host reports `desk` there. `theme` is the signed-in person's theme (`light`,
`dark` or `system`; see [settings.md](settings.md)); the framework's own pages also carry it
as `data-theme` on `<html>`, and a static or server frontend may read it from the block.

The pages Evlet serves send one Content-Security-Policy (`worker-src 'self'` and `manifest-src 'self'` are
named for the installable desk, [ui.md](ui.md#installation-and-offline-notice)). Its `img-src` is `'self' https: data:`,
since records may hold `https` image URLs. To allow only some image hosts, set
`EVLET_IMAGE_ORIGINS` for the server process to exact, lowercase `https` origins separated by
spaces (`EVLET_IMAGE_ORIGINS="https://cdn.example.com https://img.example.com"`): `img-src`
becomes `'self'`, those origins and `data:`. An empty value allows no other host. An origin with a
path, a wildcard or another scheme stops the server from starting. The variable is read once at
startup; the rendered tenant Caddyfile uses the value of the process that renders it.

`evlet.controls` serves Controls ([controls.md](controls.md)), and `evlet.settings` serves
Settings ([settings.md](settings.md)) and redirects `/settings/accounts` to `/controls/users`. Flat-layout apps cannot
register frontends yet.

## Sub-hosts, realms and API scopes

```python
# apps/crm/crm/hooks.py
from evlet import ApiScope
portal_api = ApiScope("portal", models=(Customer, Invoice), actions=((Invoice, "accept"),), endpoints=("crm.contact",))
app = AppDefinition(..., frontends=(crm, customer_portal), api_scopes=(portal_api,))

# instances/acme/routes.py
primary = Host("erp.acme.com", root=crm)
hosts = (Host("portal.acme.com", root=customer_portal),)
```

- A sub-host serves its root frontend at `/`. That frontend leaves the primary host
  unless `also_on_primary=True`. Sub-hosts serve `static` and `server` frontends; the
  framework pages (`/controls`, `/docs`, `/app`, `/settings` and the other reserved
  paths except `/assets`, `/login` and `/logout`) answer 404 there. A public host, whose root
  frontend has `auth=None`, is stricter ([Public websites](#public-websites)). A portal host also
  serves the portal subset of `/settings` (profile, password, notifications) and
  `/api/_settings/me/...`, and loads the framework's own assets when its root frontend has
  no file of that name.
- In development, sub-hosts are `.localhost` names, such as `portal.localhost`, served
  over the development port. With a primary host they are public names on HTTPS.
- **Realms.** A host's realm is `desk` on the primary host and the root frontend's
  `auth` on a sub-host: `portal`, or `public` when `auth=None`. Each role has a realm in
  `evlet_roles` ([controls.md](controls.md#roles)): the framework `portal` role and custom
  portal roles sign in on portal hosts only, and desk roles on desk hosts only. A
  mismatch gets the same "Invalid username or password" as a wrong password. Public
  hosts have no sign-in. Sessions record their realm in `evlet_sessions.realm`, and a
  session holds only while the user's role is still of that realm.
- **Cookies** are host-only, with no `Domain`, and named per realm: `evlet_session`
  for the desk and `evlet_portal_session` for portals. An instance with a `domain` serves them
  as `__Host-evlet_session` and `__Host-evlet_portal_session`, which a browser accepts only
  as Secure, host-only cookies with `Path=/`, so a sibling subdomain cannot set or shadow them.
  Instances that served the unprefixed names before sign everyone in again once after the
  update; the old cookie is ignored and expires. Sessions and cookies in every
  realm last `security.session_hours` from Controls (12 hours, or `Security(session_hours=...)` in config.py, unless lowered).
- **API scope.** `/api` on a portal sub-host serves `/api/auth/session`, `login` and `logout`,
  plus exactly what its frontend's `api` scopes list. Everything else answers 404 there,
  and permissions and row scopes still apply to every call:

  | Route | Allowed when the scope lists |
  | --- | --- |
  | `GET/POST /api/<model>`, `GET/PATCH/DELETE /api/<model>/<id>` | the model in `models` |
  | `POST /api/<model>/<id>/actions/<name>`, `.../moves/<key>` | `(Model, "<name>")` or `(Model, "<rule key>")` in `actions` |
  | `/api/<model>/measures`, `/api/<model>/aggregate`, `/api/<model>/<id>/measures` | `"measures"` in `extras` |
  | `/api/<model>/<id>/related` and `/related/...` | `"related"` in `extras` |
  | `/api/<model>/<id>/lines/...` | `"lines"` in `extras` |
  | `/api/<model>/<id>/attachments...` | `"attachments"` in `extras` |
  | `POST /api/_draft/<model>` | `"drafts"` in `extras` |
  | `/api/_services/<name>` | the name in `endpoints` |

  Every route except services also needs the model in `models`. Schema, UI, events,
  jobs, discovery, accounts and setup are never served on a sub-host.
- The `portal` role, roles based on it and the `public` role have no access to any model
  unless an app grants it in its permission rules. Controls, `/api/_controls/*` and
  `/api/auth/users` answer 404 on every sub-host.

### Multi-page sites

`Frontend(..., kind="static", routing="pages")` serves a site with one HTML file per page,
as most static site generators write it:

| Request | Serves |
| --- | --- |
| `/` | `index.html` |
| `/about/` | `about/index.html` |
| `/pricing` | `pricing.html` |
| `/about` when only `about/index.html` exists | a 301 redirect to `/about/` |
| `/pricing/` when only `pricing.html` exists | a 301 redirect to `/pricing` |
| `/style.css`, `/robots.txt` and other files | the file |
| anything else | the frontend's own `404.html` with status 404, or a plain `Not found` |

Each page has one address. A folder page ends in `/`, so its relative links (`../style.css`)
resolve from its own folder; a `.html` page has none. A redirect keeps the query string. Evlet
adds no `<base>` element in this mode, so a page's relative links stay its own. `routing="pages"`
is for static frontends only.

### Public websites

A sub-host whose root frontend has `auth=None` is a public host. It serves only the site's own
files and the public service endpoints its API scopes list, so a visitor can't tell which
instance, application or domain is behind it:

- Every path belongs to the site, except `/api/*`, paths starting with `/_` and `/.well-known/`.
  `/login`, `/assets/...`, `/controls` or `/docs` are the site's own files, or not found.
- `/api/*` serves only `/api/_services/<name>` for a `public=True` endpoint that one of the
  frontend's `api` scopes lists. `/api/auth/session`, sign-in, records, schema, events, `/_/mcp`,
  OAuth, `/.well-known/...` and `/health` answer 404 there.
- Every refusal and error answers like a missing page: the site's `404.html` with status 404, or a
  plain `Not found`. No Evlet message, header or cookie names the instance.
- Pages carry no `evlet-config` block, and Evlet removes one a page carries. A public site has no
  sign-in, so it needs none.
- Only GET and HEAD reach the site's files. HEAD answers with the headers and no body.

```python
# apps/site/site/frontends.py
from evlet import ApiScope, Frontend
www = Frontend("www", kind="static", dist="www/dist", path="/www", auth=None, routing="pages",
               suggested_host="www", api=("site.public",))

# instances/acme/routes.py
from evlet import Host
hosts = (Host("www.acme.com", root="site.www"),)
```

`Host(root=...)` takes the frontend or its id, `"<app>.<frontend>"`, so `routes.py` needs no
import. `evlet install` offers `suggested_host` as `www.<instance domain>` and writes this line;
`evlet host add` writes it, checks DNS and updates Caddy ([cli.md](cli.md#serve-a-website-on-its-own-host)).

The Playground serves a public website at `http://site.localhost:8000` (`examples/playground/site`).

### Portal users and their customer

`evlet_user_links(user_id, model, record_id)` links accounts to records. The
`own_customer(field="customer", model="customer")` row scope reads it: a portal user
sees the rows whose `field` holds a record of `model` they are linked to. Use
`field="id"` on the linked model itself.

```python
from evlet import Rule, own_customer
permissions = {
    ("portal", Customer): Rule(("read",), scope=own_customer("id")),
    ("portal", Invoice): Rule(("read",), scope=own_customer()),
}
auth.link_user(user.id, Customer, 42)      # or: evlet link-user acme buyer customer 42
auth.unlink_user(user.id, Customer, 42)
auth.user_links(user.id)                   # (("customer", 42),)
```

Links are read with the session on each request, so a change applies at once. The
Controls row scope preset `own_customer` is this same scope. A list
may filter a Link to a row-scoped model with an `eq` or `in` filter when every id is a
record the user can read, for example `{"customer": 42}` for their own customer. Other
filters and sorting on such a Link are refused with 403, since they could show which
hidden record a row points to.

### Public endpoints

Model endpoints are always private, and `auth=None` on a frontend makes nothing
public. A service endpoint opts in with `@api(..., public=True)`. It runs as the
`public` role, so its permission needs a rule such as `("public", Lead): Rule(("read",
"create"))`. Each client address gets at most 30 calls a minute and 300 an hour on
each public endpoint. This limit is built in and can't be turned off; a refused call
gets 429 with `Retry-After`.

### Client addresses behind a proxy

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

## Reserved paths

`evlet.routing.RESERVED` lists the first segments the framework owns. Matching is per
segment and ignores case: `/api` blocks `/api` and `/API/x`, not `/apis`. Any
segment starting with `_` is locked for framework internals, such as `/_/mcp`.

| First segment | Status |
| --- | --- |
| `controls`, `settings`, `api`, `app`, `assets`, `files`, `reports`, `login`, `logout`, `auth`, `setup`, `health`, `ws`, `.well-known`, `form`, `kb` | Locked |
| `docs` | Framework. The instance can turn it off. |
| `report`, `dashboard`, `search`, `print` | Reserved, 404 until built |
| anything starting with `_` | Locked |

The framework serves `/_/mcp`, `/_/oauth/*` and `/.well-known/oauth-*` for AI assistants
([connector.md](connector.md#remote-mcp-with-oauth)), on the primary host only. Other paths
under `/_/` and `/.well-known/` are 404. `evlet dev` and `evlet playground` also serve
`/_dev/signin` for one-time sign-in links, to loopback clients only
([cli.md](cli.md#development-sign-in-links)); every other server answers 404 there.

No app frontend or `routes.py` entry may use one. Boot fails with a message that
names the app and the path.

## Instance routes file

`instances/<name>/routes.py` is optional trusted Python. It is loaded on every start,
after the apps, under the same checks as `config.py`: it must be a regular file
inside the instance folder, never a symbolic link.

```python
from evlet import Host, Docs, ControlsAccess
from crm.frontends import crm

primary = Host("erp.acme.com", root=crm)   # "/" redirects to /sales
paths = {crm: "/sales"}                      # optional moves
docs = Docs(enabled=False)
controls = ControlsAccess(allow_ips=("10.0.0.0/8",), require_two_step=True)
```

- `primary` names the HTTPS host. With no `primary`, `Instance.domain` is used. When
  both are set they must be the same name, or boot fails. Either one selects the
  HTTPS origin and secure cookies, and allows binding beyond loopback. `evlet dev`
  refuses both.
- `paths` moves app frontends to another single segment. Framework frontends can't move.
- `root` on the primary host makes `/` redirect to that frontend.
- `docs`: Docs are on in development and off when a primary host or `Instance.domain`
  is set. `Docs(enabled=True)` or `Docs(enabled=False)` overrides that.
  `Docs(path="/help")` moves them to another free segment, and `Docs(roles=("admin",))`
  sends visitors who are not signed in to `/login` and answers 404 to other roles.
  Docs are never served on sub-hosts.
  `GET /api/auth/session` reports Docs as `application.docs`: the path, or `null` when
  Docs are off, on a sub-host, or the user's role is outside `Docs(roles=...)`. With
  Docs off, the browser shows no Docs links or shortcut. Docs on or off, sign-in lands on
  the person's saved start page or the first list the role can open; Docs are the start
  only when chosen in Settings or when the app has no list ([ui.md](ui.md#routes)).
- `controls` can only tighten access to Controls. It is stored with the route table
  for the Controls page.
- `hosts` lists sub-hosts, each with a root frontend (see above).
- Any other top-level name fails boot, so a typo such as `primay` is caught. Imports
  (modules, classes, functions, frontends) and names starting with `_` are skipped.
  Each known name must have its type: `paths` a dict, `hosts` a tuple, and so on.
- `evlet dev` refuses an instance whose `routes.py` sets `primary`, before it starts
  the server. Host headers must be plain lowercase `host` or `host:port`; on a primary
  host they must match its origin exactly, the same set `LocalAuth` accepts.

## Resolution

`resolve_routes(definitions, instance_config, routes_module, port=8000, roots=None)` in
`evlet/routing.py` runs in this order (`roots` maps app names to their package
folders, where static frontends keep `dist`):

1. Framework rows.
2. App frontends at their default paths, in app order.
3. Moves, sub-hosts and the primary root from `routes.py`.
4. The clash check across the table, per host and first segment, ignoring case.
   Two apps on one path fail with, for example,
   `crm.portal and sales.portal both want /portal on erp.acme.com. Move one in instances/acme/routes.py.`
5. Freeze.

The `RouteTable` is immutable. It exposes `match(host, path)` returning
`(frontend, base, rest)` or `None`, `redirect(host, path)`, `hosts()`, `origins()`,
`realm(host)`, `realms()`, `scopes(host)` and `rows()`. Paths with no mounted base
belong to the desk shell at `/`, which serves the host root.
`LocalAuth(origins=table.origins(), realms=table.realms())` takes its hosts and realms
from the table.

## Hosts from data

`routes.py` is read once at start, and a clash there fails the boot. A sub-host can also be
kept as data, in the framework table `evlet_hosts` (added by the framework migration
`0019_hosts`), and served without a restart:

```sh
evlet host add acme www.acme.com --root site.www --live
```

- **Sub-hosts only.** The primary host and `routes.py` stay in code, and code wins a clash: a
  row for the primary host or for a host `routes.py` lists is skipped. A host from data leaves
  its frontend's paths on the primary host as they are (like `Host(..., also_on_primary=True)`),
  so adding or removing one never moves a path. It gets the frontend's sign-in realm and API
  scopes like a `routes.py` sub-host. While the instance has no domain, hosts from data are
  `.localhost` names, as in `routes.py`.
- **Each row** holds the host, its target, a status (`pending`, `active` or `disabled`), what
  the last DNS check found, when it ran, and its error. The target is a frontend id such as
  `site.www` (a static or server frontend). A target without a dot is the name of an
  [instance site](sites.md), which the host then serves; a row naming no site is refused.
- **Activation.** A host starts `pending`. It becomes `active` once its DNS points here, by the
  same check as `evlet proxy --check` (with the address saved in `deploy/server.json` when there
  is one). `evlet host check` runs it at once; the framework job `evlet_host_check` runs it on
  pending hosts every minute, scheduled once the instance has a host from data. A check that
  fails later keeps an active host active and records the error, so a resolver hiccup never
  takes a site down; `evlet host disable` stops serving one.
- **Only active hosts are served**, and only they get 200 from `/_/tls-allowed`, so Caddy's
  on-demand TLS gets a certificate for a host once its DNS check passed and never for a pending
  or disabled one.
- **No restart.** Each change bumps a version row (`evlet_hosts_version`). Every request already
  reads the Controls config version, and the same statement reads this row, so it costs no extra
  statement; when it moved, the process rebuilds its `RouteTable` from the
  code table plus the active rows (`evlet.routing.with_hosts`) and swaps it in, with the origins,
  Host check and realms of `LocalAuth`. A host added by the CLI, a job or another process is
  served from that process's next request. An instance with no hosts from data keeps the table it built at
  start.
- **A bad row never fails the boot.** A row the table can't serve (its app was removed, its
  frontend became an evlet frontend, `routes.py` took the host) is skipped, logged, and listed
  under Needs attention in Controls until it is fixed or removed.
- **Writes are audited** in the audit log (area Hosts), with the account, `cli` or `system`
  (the check job).

| Command | What it does |
|---|---|
| `evlet host add NAME HOST --root APP.FRONTEND --live [--ip ADDR] [--apply]` | Add a pending host and check its DNS at once; `--root SITE` serves an instance site |
| `evlet host check NAME [HOST ...] [--ip ADDR] [--apply]` | Check hosts from data (default: all but disabled) |
| `evlet host disable NAME HOST` / `evlet host enable NAME HOST` | Stop serving a host / set it back to pending |
| `evlet host remove NAME HOST [--apply]` | Remove a host from data (or from `routes.py` when it lists the host) |
| `evlet host list NAME` | The `routes.py` hosts, then the hosts from data with their status |

With Caddy's on-demand TLS ([below](#many-instances-on-one-server)) nothing else is needed.
With a Caddy site per host, `evlet proxy` and the files `evlet host` writes include the active
hosts from data like `routes.py` sub-hosts; `--apply` on `host add --live`, `host check` and
`host remove` writes the site again and reloads Caddy without restarting the service.

Controls, Routing lists the hosts from data for admins, who can add, check, disable, enable and
remove them there (`/api/_controls/routing/hosts`, admin only). The functions behind both are
`list_hosts`, `add_host`, `remove_host`, `set_host_status` and `check_hosts` in `evlet/hosts.py`;
each takes the application's `Business` and an `actor` name.

### Instance sites

A host from data can also serve an [instance site](sites.md): a public website the instance keeps
itself, in `instances/<name>/sites/`, with no app package. It is published and rolled back with
`evlet sites` or `evlet.sites`, and served on its own public host only, with `frontend_response`
like a static frontend of `auth=None`, plus cache headers: pages get an `ETag` with `no-cache`
(and `304` on a matching `If-None-Match`), files with a content hash in their name are immutable
for a year, and every other response keeps `no-store`.

## `evlet routes`

```text
$ evlet routes acme
HOST              PATH        SERVES                SIGN-IN   SOURCE
erp.acme.com      /controls   evlet.controls        control   locked
erp.acme.com      /settings   evlet.settings        desk      locked
erp.acme.com      /app        evlet.desk            desk      locked
erp.acme.com      /reports    evlet.reports         desk      locked
erp.acme.com      /login      evlet.login           public    locked
erp.acme.com      /assets     evlet.assets          public    locked
erp.acme.com      /health     evlet.health          public    locked
erp.acme.com      /api/*      evlet.api             desk      locked
erp.acme.com      /sales      crm.crm               desk      routes.py
erp.acme.com      /           -> /sales             desk      routes.py
portal.acme.com   /           crm.customer_portal   portal    routes.py
portal.acme.com   /api/*      crm.portal (scoped)   portal    routes.py
```

In development the host column shows `localhost`. `--port` sets the port used for the
loopback origins.

## `evlet proxy`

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
  ([cli.md](cli.md#serve-a-site-on-a-domain-in-one-go)). The nginx output answers such a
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
- Files written by Evlet 0.4.0 and earlier refuse every `/_/` path, so remote MCP and
  mailbox sign-in get 404. Write the file again and reload the proxy. A site made with
  `evlet setup --host` updates with the same command and `--apply`
  ([cli.md](cli.md#serve-a-site-on-a-domain-in-one-go)).

### Many instances on one server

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
restart ([Hosts from data](#hosts-from-data)), or `--routes-only`, which only edits `routes.py`, then
restart the instance. Caddy asks `/_/tls-allowed` on the first visit and gets the certificate then;
a host from data gets 200 there only once it is active.
Add the `strict_sni_host` global option to this Caddyfile too.

Caddy takes one `ask` URL, so with several instances on different ports, keep one site
block per instance (the `evlet proxy` output), or give the project an endpoint: it answers the one
ask for every instance and adds each instance's hosts to Caddy through its admin API
([project-endpoint.md](project-endpoint.md#caddy)). For that, each instance also answers
`GET /_/manage/hosts/served` on its management channel (loopback, with the instance's token;
[project-endpoint.md](project-endpoint.md#the-management-channel)) with the hosts it serves now (primary,
`routes.py` sub-hosts and active hosts from data), from the same route table as `/_/tls-allowed`; the
`evlet proxy` output refuses it from outside like every internal `/_/` path.
