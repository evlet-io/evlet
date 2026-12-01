# Hosts, realms and portals

An instance can serve frontends on their own sub-hosts, with their own sign-in realm and the API
scopes they may call. This page also covers portal users, public endpoints and the instance's
`routes.py`. [Frontends and routing](../concepts/routing.md) explains frontends and route resolution.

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
  `evlet_roles` ([Roles](controls.md#roles)): the framework `portal` role and custom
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

## Multi-page sites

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

## Public websites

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
`evlet host add` writes it, checks DNS and updates Caddy ([Serve a website on its own host](../operations/deploy.md#serve-a-website-on-its-own-host)).

The Playground serves a public website at `http://site.localhost:8000` (`examples/playground/site`).

## Portal users and their customer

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

## Public endpoints

Model endpoints are always private, and `auth=None` on a frontend makes nothing
public. A service endpoint opts in with `@api(..., public=True)`. It runs as the
`public` role, so its permission needs a rule such as `("public", Lead): Rule(("read",
"create"))`. Each client address gets at most 30 calls a minute and 300 an hour on
each public endpoint. This limit is built in and can't be turned off; a refused call
gets 429 with `Retry-After`.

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
  only when chosen in Settings or when the app has no list ([Routes](../reference/ui-routes.md#routes)).
- `controls` can only tighten access to Controls. It is stored with the route table
  for the Controls page.
- `hosts` lists sub-hosts, each with a root frontend (see above).
- Any other top-level name fails boot, so a typo such as `primay` is caught. Imports
  (modules, classes, functions, frontends) and names starting with `_` are skipped.
  Each known name must have its type: `paths` a dict, `hosts` a tuple, and so on.
- `evlet dev` refuses an instance whose `routes.py` sets `primary`, before it starts
  the server. Host headers must be plain lowercase `host` or `host:port`; on a primary
  host they must match its origin exactly, the same set `LocalAuth` accepts.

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

With Caddy's on-demand TLS ([Several instances behind a proxy](../operations/proxy.md#many-instances-on-one-server)) nothing else is needed.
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

