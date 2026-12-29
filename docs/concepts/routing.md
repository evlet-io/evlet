# Frontends and routing

An instance resolves every host and path once, at start-up, into a frozen route
table. Dispatch, the allowed browser origins and `evlet routes` all read that table.
It is never cached to disk.

An instance with no `routes.py` serves the default URLs: the desk shell at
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
| `routing` | Static frontends: `"app"` (default) or `"pages"` ([multi-page sites](../guides/hosts-and-realms.md#multi-page-sites)). |
| `suggested_host` | Static and server frontends: one label such as `"www"`, which `evlet install` offers as `www.<instance domain>`. |
| `assistants` | Static portal frontends with an API scope: the page that asks a person to connect an AI assistant, such as `"/connect"` ([Assistants on a portal](../guides/mcp-clients.md#assistants-on-a-portal)). |

The framework has its own frontends: `evlet.desk` at `/app` (the generated screens),
`evlet.docs` at `/docs`, `evlet.controls` at `/controls` and `evlet.settings` at
`/settings`.
Controls links back to the last app page, or `/` ([Between the app and Controls](../reference/ui-shell.md#between-the-app-and-controls)).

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
  [Multi-page sites](../guides/hosts-and-realms.md#multi-page-sites). The CSP is the desk's, plus the frontend's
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

Pages on a public host carry no block at all ([Public websites](../guides/hosts-and-realms.md#public-websites)).
The desk shell's router and API client read `base`, `docs` and `api` from it, so one
build runs at `/customer-portal` on the primary host and at `/` on a sub-host. `realm` is
the host's realm, which decides the session cookie: a portal frontend also mounted on
the primary host reports `desk` there. `theme` is the signed-in person's theme (`light`,
`dark` or `system`; see [Settings](../guides/settings.md)); the framework's own pages also carry it
as `data-theme` on `<html>`, and a static or server frontend may read it from the block.

The pages Evlet serves send one Content-Security-Policy (`worker-src 'self'` and `manifest-src 'self'` are
named for the installable desk, [Installation and offline notice](../reference/ui-shell.md#installation-and-offline-notice)). Its `img-src` is `'self' https: data:`,
since records may hold `https` image URLs. To allow only some image hosts, set
`EVLET_IMAGE_ORIGINS` for the server process to exact, lowercase `https` origins separated by
spaces (`EVLET_IMAGE_ORIGINS="https://cdn.example.com https://img.example.com"`): `img-src`
becomes `'self'`, those origins and `data:`. An empty value allows no other host. An origin with a
path, a wildcard or another scheme stops the server from starting. The variable is read once at
startup; the rendered tenant Caddyfile uses the value of the process that renders it.

`evlet.controls` serves Controls ([Controls](../guides/controls.md)), and `evlet.settings` serves
Settings ([Settings](../guides/settings.md)) and redirects `/settings/accounts` to `/controls/users`. A flat-layout app
declares its `Frontend` and `ApiScope` objects in `frontends.py` ([App layout](../reference/app-layout.md)).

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
([Remote MCP with OAuth](../guides/mcp-clients.md#remote-mcp-with-oauth)), on the primary host only. Other paths
under `/_/` and `/.well-known/` are 404. `evlet dev` and `evlet playground` also serve
`/_dev/signin` for one-time sign-in links, to loopback clients only
([Development sign-in links](../reference/cli.md#development-sign-in-links)); every other server answers 404 there.

No app frontend or `routes.py` entry may use one. Boot fails with a message that
names the app and the path.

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

