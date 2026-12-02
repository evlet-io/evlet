# UI routes and build

The browser routes the interface serves, and how it is built.

## Routes

The Python server returns the app for these paths (`evlet/ui/routes.py`, through the
instance route table in [Frontends and routing](../concepts/routing.md)). Any other path outside `/api/` and
`/assets/` returns the app with status 404, so the browser shows its own page.
`/docs` is on in development and off once an instance sets a domain, unless its
`routes.py` turns it on. The session's `application.docs` tells the browser; with
Docs off it hides the Docs links.

The start page is the same with Docs on or off. After sign-in, at `/`, at the model base
(`/app`) and at any address that matches no route, the browser opens the start page saved in
Settings, else the first list the role can open. It opens Docs only when that is the saved
start page, or when the app has no list at all. With no list and Docs off it says there is
nothing to open yet.

| Path | Screen |
| --- | --- |
| `/`, `/login` | Sign-in, or the start page when signed in. `/login?user=NAME` fills in the username, and `Security(admin_sign_in=True)` fills in `admin`. An account without a password yet sees "Set your password" first |
| `/docs`, `/docs/<topic>` | Docs |
| `/app/<model>` | List (and board, when `Meta.board` names the State). Search, sort, page, view and filters are in the query |
| `/app/<model>/new` | New record. Query values fill writable fields: `?customer=4` |
| `/app/<model>/<id>` | Record view |
| `/app/<model>/<id>/view` | Older record link; opens the record view |
| `/app/_page/<app>.<name>`, `/app/_page/<app>.<name>/<item>` | An app's own page (`evlet.Page`) inside the desk, with `item` passed to it ([App pages](ui-shell.md#app-pages)). Undeclared pages are not found |
| `/settings/<page>`, `/settings/app/<app>` | Settings ([Settings](../guides/settings.md)); `/settings` opens the last page |
| `/settings/accounts` | Redirects to `/controls/users` |
| `/controls`, `/controls/<page>` | Controls ([Controls](../guides/controls.md)), a separate page for roles that open it |
| `/eva`, `/eva/<chat>`, `/eva/tasks` | Eva's chat and scheduled tasks ([Eva](../guides/eva.md)). Served only when config.py turns Eva on; the page asks `/api/_eva` and shows nothing of Eva to people without it |
| `/reports`, `/reports/<name>` | The reports this role may run, and one report's view ([Reports](../guides/reports.md)) |
| `/?explorer=reports`, `data`, `dashboards` | The Explorer ([Shell, search and shortcuts](ui-shell.md#explorer)) |

## Build and run

From the repository:

```sh
bash scripts/playground.sh --setup
```

Open http://127.0.0.1:5173. Keep the launcher running. Python source changes reload
the backend; browser source changes update through Vite. Set `EVLET_RELOAD=0` to turn
off backend reload. The launcher uses loopback and does not replace an occupied port.
In development, http://127.0.0.1:5173/evlet.html opens the component Library. It is
not part of the production build.

Build the bundled UI before building a Python distribution:

```sh
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/python -m build --no-isolation
```

`npm run build` type checks, builds `frontend/index.html` into `frontend/dist` and copies
it into `evlet/ui/static/`. The wheel serves those files through `Application`,
including direct URLs and browser refresh. Installed Python applications do not need
Node. Node is needed when changing the browser code or building from source.

The production page loads no external fonts or scripts, so it works under the server's
content security policy (`default-src 'self'`). It uses the system font stack.

