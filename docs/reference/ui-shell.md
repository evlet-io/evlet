# Shell, search and shortcuts

The shell around every screen: the top bar, search, the Explorer, the breadcrumb, keyboard
shortcuts and installing the app.

## Top bar: Search and Explorer

The top bar runs across the whole window, over the sidebar and the main column, on the white surface
with a light divider under it. From left to right it holds the drawer button (phones only) and the **Evlet
brand**; then, on the right, the **search** button, the **history**
button, notifications and the shortcuts button. The breadcrumb is not in the top bar: it is a small line
above each page's title ([Breadcrumb](#breadcrumb)).

- **Brand.** The Evlet logo, the same artwork and size as on the sign-in page and before: the
  horizontal evlet.io lockup, 26 px tall (`evlet-logo-primary.svg`, and `evlet-logo-white.svg` in dark
  themes). The brand is shown here; the sidebar shows it only as a drawer on narrow windows.
- **Switcher.** The compact Workspace button is at the top of the sidebar ([Sidebar and workspaces](../guides/workspaces.md#sidebar-and-workspaces)).
- **Width.** With the sidebar expanded, the brand takes the sidebar's width. With the sidebar collapsed it takes
  only the room it needs: the Evlet mark alone (`evlet-icon-blue.svg`, 26 px).
- **Narrow windows** keep the main column at least about 600 px wide, in two steps. At 1220 px and
  under, the sidebar and the switcher leave the page: a menu button at the top bar's left opens them as a
  drawer over the page, with the brand at its top (the same lockup and size as the top bar), the
  switcher, then the navigation. Esc, a click outside or opening a page closes it. The collapsed rail
  is for wider windows only. A record whose own frame is under 960 px wide (about a 960 px window, or
  any side panel of default width) has no side column: a button at the end of the breadcrumb row (the
  `panel-right` icon) opens it as a drawer on the right. This step follows the record's width, not the window's.
- **Phones** (under 760 px): the menu button, then on the right the search icon, history and
  notifications. The page never scrolls sideways.

- **History** (`history` icon, tooltip "Recent records") sits on the right, after the search button and
  directly left of the notification bell. A click or Arrow Down opens this session's recent records, as
  before. On phones it stays visible.
- **Search** is one button in a box, with the search icon, the word "Search" and its key ("⌘K" on a
  Mac, "Ctrl+K" elsewhere; the tooltip reads "Search ⌘K" or "Search Ctrl+K"). It opens the search
  palette, as do ⌘K and Ctrl K. The top bar has no Explorer button.
- **Explorer, from the palette.** At the end of the palette's search field is an icon-only button with
  the app grid icon (`layout-grid`), named "Explorer", with the tooltip "Explorer G E" on hover and
  focus. Tab reaches it from the field. It is flat, with 4 px corners. A click closes the palette and
  opens the Explorer (`/?explorer=<view>`) on the view this person used last on this device
  (`evlet.<username>.explorer.view`; Reports the first time), as does G then E anywhere. When the field
  has text, the Explorer's search is filled with it (`?q=`), as with the entries below.
- **The palette reaches the Explorer too.** Typing "explorer" lists **Explorer** and **Explorer:
  Reports / Data / Dashboards** (and **Ledger reports** when there are any) under Pages. Any typed
  text also offers, last, **Search all reports for "…"** and **Search all data for "…"**, which open
  that view with its search box filled (`?q=`). They stay offered when nothing else matches.
- **Phones** (under 760 px) show only the search icon button; the Explorer button stays in the
  palette's field.
- **One mark at a time.** The sidebar has no Explorer button, and a URL shortcut is marked only on its
  own address, so the Explorer page never shows two active items.

## Breadcrumb

The breadcrumb is a small muted line (12.5 px) in the main area, directly above the page's title and
aligned with it: "Sales / Invoices", the crumbs joined by slashes, the page itself last. List pages,
record pages, reports and the Reports page, Docs, the Explorer, Settings and Eva's scheduled tasks
place it there (`ctx.crumbBar()`); a record in a list's side panel has none, the list above it has
the one. It scrolls away with the title.

- The first crumb names the workspace the page belongs to (the first declared one holding it).
  Clicking it shows that workspace in the sidebar, the page staying open. When the page's next crumb
  has the workspace's name, the two are one crumb, and a later crumb that only repeats it (a report group
  named like the workspace) is left out: "Sales / Reports / Invoice register".
- A record's last crumb is its document number when the model has one ("Projects / PRJ-2026-0021"),
  else its title. The last crumb is darker than the others.
- Phones keep the last two crumbs; a long last crumb is cut with an ellipsis.

## Explorer

**Explorer**, from the button in the search palette's field, opens a page with three views (four with ledger reports):

- **Reports**: a card for every report the person may run, from every app, with its name, app and
  description (when the server sends one).
- **Ledger reports**: the reports over a ledger model (`source_kind` "ledger"), in the same cards.
  The view shows only when the person may run at least one; an old link to it opens Reports.
- **Data**: a card for every model the person can read, with its label, app and description. Child
  tables are left out. Ledger models have no public surface, so the schema never lists them. A card
  shows a record count only when the person turned sidebar counts on in Settings; the Explorer never
  asks for counts of its own.
- **Dashboards**: "No dashboards yet". The framework has no dashboards.

Reports, Ledger reports and Data have a search box (name, description and app) and an app filter. A card opens the
report or the list. The address is `/?explorer=<view>`: the root path is the one desk path the server
always serves, so the Explorer needs no server route, and a link or a refresh opens the same view.
The search palette lists it and each of its views under Pages, and opens it with a search filled
in. Report cards use the report icon and Data cards the list icon ([Navigation icons](../guides/workspaces.md#navigation-icons)).

## App pages

An app may draw a page of its own inside the desk's main area, such as a dashboard or a custom view of one record.
The sidebar, top bar and breadcrumb stay around it, as for a list or a report. Declare it with `Page`, in `pages.py`
of a flat app (or `AppDefinition(pages=...)`):

```python
# apps/atlas/pages.py
from evlet import Page

overview = Page('overview', 'pages/overview.js', 'Overview', icon='layout-dashboard')
project = Page('project', 'pages/project.js', 'Project', roles=('admin', 'pm'))
```

- The desk serves it at `/app/_page/<app>.<name>`, and `/app/_page/<app>.<name>/<item>` passes `item` (a record id,
  say) to the page. `_page` can never be a model name, so the address never clashes with a list.
- `script` is a `.js` file relative to the app package, served like model scripts (`/assets/scripts/<hash>/<path>`),
  as an ES module that may import the app's other `.js` files. The server never runs it.
- `roles` narrows who sees the page in the schema (`pages` in `/api/schema`); without it every desk role does. It
  hides nothing on the server: every call the page makes is checked as for any screen.
- A workspace opens it with `Shortcut(url='/app/_page/atlas.overview', label='Overview')`, or as its Home.

The script's default export draws the page into the element it gets, and may return a cleanup function:

```js
export default function overview(el, page) {
  page.title('Overview');
  page.api.service('atlas.overview').then(data => { el.textContent = `Hello ${data.user}`; });
  return () => {};
}
```

`page` is frozen and is the whole surface: `key`, `item`, `user` (`id`, `username`, `role`), `api.service(name,
params, method)`, `api.get`, `api.list`, `api.create`, `api.update`, `api.move`, `api.action`, `api.note`,
`api.request(method, '/api/...', body, ifMatch)`, `href(model, id)` (a record, a list, or another page as
`href('atlas.project', id)`), `go(href)`, `title(text, crumbs)`, `toast(text, tone)`, `confirm(text)` and `error(failure)`.
Links to desk addresses open in place. A page that brings its own CSS scopes it under its own class and reads the
desk's theme variables (`--fg`, `--surface`, `--border`, `--accent`, `--t-<tint>`), so it follows light and dark.

## Between the app and Controls

People who may open Controls reach it from **Controls** in the account menu, or **Go to Controls**
in the search palette. Both open it in a new tab. In Controls, **Back to <app>** sits at the top of
the sidebar, on phones too. It is a real link, so a plain click goes back in the same tab and Cmd
or Ctrl click opens a new one. It goes to the last app page this browser had open for the person,
kept in localStorage (`evlet.last_app.<user>`, a same-origin path only). With none, it goes to `/`,
which opens the person's start page. The server stores no last app page.

The development-only `/ui` and `/m/<model>` paths of the earlier preview are gone.
Signing in keeps the address the user opened. A record with unsaved changes asks
before the page changes or the tab closes.

## Keyboard shortcuts

Lists, record forms and dialogs follow the keys people know from other apps. Mod is ⌘ on a Mac and
Ctrl on Windows and Linux; the help sheet, tooltips and menus write each key the way the platform
does (⌘S and ⇧⌘D on a Mac, Ctrl+S and Ctrl+Shift+D elsewhere).

| Keys | Where | What it does |
|---|---|---|
| Mod+S | Record form, new or saved | Save, as the Save (or Create) button does: the same checks, errors and jump to the first error. With nothing changed it does nothing. It works while typing in a field or the rich text editor, and never opens the browser's Save Page |
| Mod+S | Dialog | The main action: Confirm, Save, Run, the primary button of a prompt |
| Mod+Shift+D | Saved record | Delete: opens the usual confirmation. Only where the record's More menu has Delete (the role may delete, the record is not locked or posted) |
| Mod+Shift+D | New record | Discard it and go back to the list, asking first when something was typed |
| Mod+Shift+D | Dialog | Cancel, as Esc does |
| Alt+N (⌥N) | List and record page | A new record of the model, on its page or in the side panel as the list's New does |
| Alt+Shift+D (⌥⇧D) | Saved record | [Duplicate](ui-record-page.md#duplicate): a new, unsaved copy of the record, where the record is. Only where the More menu has Duplicate; nothing on a new record |
| C | List | A new record (kept from before) |
| / | List | Focus the list's search |
| Enter | List row | Open the focused row |
| ← → ↑ ↓ | Dialog actions | Move between the footer's buttons, wrapping; Enter presses the focused one |
| ? | Anywhere | The shortcut sheet: this screen's keys, then those that work everywhere and in a dialog |

- **New is Alt+N, not Ctrl+N.** Browsers keep Ctrl+N and ⌘N for a new window, so a page can't use them.
  Alt+N is read from the physical key, because Option+N on a Mac types an accent.
- **Duplicate is Alt+Shift+D.** Like Alt+N it is read from the physical key, because Option+Shift+D
  on a Mac types a character.
- **Plain keys stay out of the way.** C, / and ? never fire while typing in a field. Mod+S does.
- **Mod+S commits what is typed first.** In a text field, a child table cell being edited or the
  title being edited in place, it commits the typing, as leaving it would, and the save includes it. Only when that commit fails (the text can't be read, or a required field is empty) does Mod+S
  stop: the field shows its error, a "Not saved. Check the highlighted values." message appears, and
  the focus stays in the field. On any other control (a select, tags, an image, a link picker) a
  stale error from the server does not stop it: the save runs, as with the Save button, and the
  server answers again.
- **One screen at a time.** A shortcut acts on the screen that holds the focus. With a record open in a
  side panel, the keys act on that record while the focus is inside the panel, and on the list
  otherwise (Alt+N from the panel opens the new record in the panel). Nothing on the screen fires while
  a dialog is open: the dialog answers Mod+S and Mod+Shift+D itself.
- **A held key acts once.** Key repeat never saves, deletes, duplicates or opens a second record.
- **Dialogs.** A dialog without a field (a confirm, the unsaved-changes prompt) focuses its main
  action, so Enter answers it. A dialog that asks for input (an action's inputs, a move's values, a
  prompt) focuses its first field, and Mod+S submits it. Focus stays in the dialog and goes back to
  what opened it.
- **Delete always asks.** Mod+Shift+D only opens the confirmation, with Delete focused. Deleting takes
  a second, separate key: Enter or Mod+S. An arrow key moves to Cancel.

## Installation and offline notice

The bundled desk (`/`, `/app`, sign-in, Docs and Settings), on HTTPS or a secure localhost
development origin, is an installable web app. Custom mounts, custom or public frontends and
portal Settings are not.

**Manifest.** Every instance serves `/assets/evlet.webmanifest` (`application/manifest+json`,
`Cache-Control: no-cache`). Its `name` is the application's name (`Application(name=)`), and
its `short_name` is that name, or its first word when the name is longer than 12 characters.
It opens `/` with scope `/` in a `standalone` window, with the Evlet colours (`theme_color`
`#2563eb`, `background_color` `#f4f5f8`) and three PNG icons: 192 and 512 px, and a 512 px
maskable one. The icons are the Evlet mark, unchanged and scaled onto a transparent background
or, for the maskable and iOS icons, onto the page background. The page adds the manifest
link, `apple-touch-icon` (180 px) and the `apple-mobile-web-app-*` tags for iOS.

**Worker.** Each desk page registers `/assets/evlet-sw.js` with scope `/` (it is served with
`Service-Worker-Allowed: /` and `Cache-Control: no-cache`). It sends page navigations to the
network first. When the network fails, it shows the fixed public notice
`/assets/evlet-offline.html`, which carries no injected configuration or user data. Navigation
HTML, sessions, API responses, records and mutations are never cached, queued or replayed, and
the worker never touches `/api`.

**Offline notice and static assets** (in Appearance) is an explicit device preference, off by
default. Only when it is on does the worker keep up to 64 of the fingerprinted JavaScript, CSS
or font files of the Evlet build it ships with, plus the public icon. `vite build` writes their
names into the worker. Only those files are served cache-first. The icon is fetched from the
network each time and its copy is used only offline. Any other `/assets/` file, such as an app's
own script, is never cached. Requests for these assets omit credentials. Turning the preference
off deletes the asset cache and leaves the worker for the offline notice. A non-sensitive
disabled marker stops a restarted worker from recreating the cache. The worker reads that
marker again when the preference is turned back on, so a worker still running since it was
turned off resumes without a browser restart. Browser storage failures do not block ordinary
online assets.

**Updates.** `vite build` also writes a fingerprint of the build into the worker, so each release
is a new worker with its own cache names. When it activates, it deletes the caches of earlier
builds. Updates wait for existing tabs to close: there is no automatic activation, reload or
takeover of editors. Finish or keep your work before closing tabs. Until then, the old worker
still sends pages to the network, and the new pages' files are not in its list, so a release
never serves a previous release's assets.

**Install offer.** When the browser offers installation (`beforeinstallprompt`), a small
"Install Evlet" banner appears above the page. **Install** opens the browser's own prompt, and
the close button hides the banner on this device (`evlet.install-offer` in localStorage). The
banner never shows in an installed window (`display-mode: standalone`) or after `appinstalled`.
iOS has no prompt. There, the banner is a one-line "Tap Share, then Add to Home Screen" hint that
can be dismissed the same way. Appearance keeps its **Install** button too.

**Security.** The manifest, worker, offline notice and icons are public bundled assets under
`/assets`, like the rest of the build, because browsers fetch them without credentials. Nothing
else becomes reachable before sign-in. The pages' Content-Security-Policy names
`worker-src 'self'` and `manifest-src 'self'`, the same as its `default-src 'self'`.
Installation itself does not enable offline business workflows.

