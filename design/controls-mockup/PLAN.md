# Controls on the Evlet CSS package: plan

> Implemented in the Controls rebuild. The approved mockup (`controls.html`) and its screenshots were
> reference only and are not shipped; `after/` holds a few screenshots of the result. What was built and
> what differs from this plan is in docs/controls.md and the pull request.

Mockup: `mockup/controls.html` (one file, open it offline). Before/after: `compare.html`.

## What changes

- Controls drops its own look (`controls/controls.css`: `.ctl-side`, `.ctl-tile`, `.ctl-card`, its badges and rows) and uses the Evlet stylesheet (`ui/styles.css`) and the `ui/base` and `ui/layers` components. Most pages already use `Button`, `Icon`, `StatusPill`, `Switch`, `Checkbox`, `openModal` and `toast`. What is left is the shell, the cards and the one-off classes.
- It gets its own identity through tokens rather than new components:
  - a graphite **system strip** across the top: instance name and host, a Production or Development badge, the instance and project ids with copy buttons, the Evlet version and config version, a health button showing the Needs attention count, Jump to (Ctrl/Cmd+K) and Back to app;
  - a graphite **section rail** whose items carry status counts;
  - a single **system teal** accent where model pages use blue;
  - a cooler grey work area;
  - denser tables (36px rows instead of 44px);
  - monospace for ids, keys, hosts, releases and setting keys.
- Sections are regrouped. Today: Overview, People, Access, Connections, AI, Build, System. Proposed:
  - Overview and Needs attention
  - People & access: Users; Roles & permissions (one page); Sign-in & security
  - Configuration: Settings, Overrides, Apps & models (Models, Naming, Periods, Currencies and Print designs become tabs)
  - Infrastructure: Hosts & routing, Sites, Proxy & TLS, Jobs, Backups
  - AI & integrations: AI & MCP (Eva, MCP, Usage and approvals), Connectors & email, API keys
  - Audit & logs: Audit log, Tool log
  - System: ids, runtime, migrations, backups
- Needs attention gets its own page. Each item links to the section that fixes it and leaves the list once it is fixed. The same count shows in the strip and on the rail.
- One change set for every override (permissions, role flags, settings). The save bar moves onto the graphite shell, so it reads as a system action. Review shows a diff, Ctrl/Cmd+S saves and leaving the page warns. This is the existing `Drafts` model; only the presentation changes.

## Reused as-is (verbatim classes in the mockup)

From `frontend/src/evlet/ui/styles.css`:

- tokens for both themes, plus `.btn` (primary, ghost, sm, icon, danger-soft)
- `.seg`, `.input`, `.search-field`
- `.avatar`, `.pill`, `.chip`
- `.ph` page header, `.tabs` and `.pill-tabs`, `.toolbar`
- `.table-wrap` and `.dt`
- `.scrim`, `.modal` with `.fld` fields, the `.palette` list, `.pop` and `.mi`, `.toasts`, `.empty`
- `.check`, `.sw`

The mockup copies those line ranges unedited; `tmp/src/build.py` names each range. The fonts are Evlet's own (IBM Plex Sans and JetBrains Mono, embedded), and the icons are Evlet's Lucide subset plus eight additions: server, shield, key, database, hard-drive, bot, triangle-alert and terminal.

## The Controls theme: tokens overridden

The overrides are scoped to `:root.ev-controls` (the class goes on `<html>` of `/controls`). Dark mode repeats them under the media query and under `[data-theme="dark"]`, the same way `styles.css` does.

| Token | Light | Dark | Why |
|---|---|---|---|
| `--accent`, `--accent-hover`, `--accent-soft`, `--accent-ring`, `--accent-solid`, `--accent-solid-hover`, `--nav-on-fg`, `--nav-on-bg` | teal `#0b7a70` | `#3cc7b4`, with solid `#0f7f71` | The system accent, distinct from the app's blue |
| `--page-bg`, `--bg-subtle`, `--bg-muted`, `--side-bg`, `--border`, `--divider` | cooler greys (`#edf0f3` …) | near-black (`#0b0e11` …) | Reads as an instrument panel, not a document |
| `--r-card` | 4px | 4px | Squarer cards |
| `--sidebar-w`, `--topbar-h` | 232px, 44px | same | Rail and strip |

New tokens, all prefixed `--ctl-`:

- shell: `shell-bg`, `shell-bg-2`, `shell-fg`, `shell-fg-2`, `shell-fg-3`, `shell-line`, `shell-hover`, `shell-on`, `signal`, `shell-green`, `shell-amber`, `shell-rose`
- status: `ok`, `warn` and `err` map to `--t-green`, `--t-amber` and `--t-rose`
- density: `row-h`, `head-h`
- drafts: `dirty`, `dirty-bg`

The shell is graphite in both modes. Amber stays reserved for unsaved changes and warnings, so it never competes with the accent.

## What stays custom, and why

- **Permissions matrix**: models × read, create, update, delete and actions. It shows what the app files allow (greyed when not allowed), cells with unsaved changes, row and field rule chips that open their editors, and the source (Default, App, Override or Draft). No table component handles a grid of checkboxes with per-cell dirty state and the "write needs read" coupling. It is built from `.dt` and `.check`.
- The **change bar**, **diff** (`del`/`ins`), **key-value lists**, **health dots**, the **attention rows**, the **system strip** and the **rail**: small Controls components on tokens only, with no colour literals.
- The print designer, naming tester and Models field editor keep their current custom UI inside the new shell. The mockup does not cover them.

## How it would be built (no new runtime dependencies)

1. `frontend/src/evlet/controls/theme.css`: the token block from the mockup's `theme.css`, imported first by `controls/app.ts`. Controls sets `document.documentElement.classList.add('ev-controls')` when it mounts. Extend `tests/theme.test.ts` so the two dark blocks must match and the shell text passes contrast checks.
2. `controls/app.ts`: replace `Shell()` with `SystemStrip(ctx)`, `Rail(ctx)` and `ChangeBar(ctx)`, add a `NAV` with the new groups, and keep the old routes as redirects (for example `/controls/permissions` to `roles`). Add a small Controls jump list that uses the `.palette` markup. The app's `app/palette.ts` is model-oriented, so it is not reused directly.
3. `controls/controls.css`: delete what Evlet now provides and keep the matrix, kv, diff, attention, strip and rail rules (roughly half the file).
4. Pages: `people.ts` (Users, plus Roles merged with `access.ts` PermissionsPage), `access.ts` (Security), `system.ts` (Routing becomes Hosts; Jobs; Overrides; Audit), `connections.ts`, `ai.ts` with `eva.ts` and `log.ts`, `models.ts` and its siblings as tabs. Each moves to `.ph`, `.dt`, `.pill` and `.tabs`.
5. New pages and endpoints in `evlet/controls.py` and `evlet/controls_system.py`:
   - Sites: list, releases, publish and rollback over the existing `evlet/sites.py` functions, gated by Manage sites.
   - Backups: list and create over `cli/backup.py` logic. Restore should stay a shell command at first, or come behind a typed confirmation and a fresh safety backup.
   - Proxy & TLS: read only.
   - Migrations list on System.
   - `mode` and a health summary added to `/api/_controls/state`.
   - Needs attention already comes from the server; extend it with backups, sites and approvals.
6. Docs: `docs/controls.md` (section names), `docs/ui-framework.md` (the `ev-controls` theme).

## Risks

- **Scope creep**: Sites, Backups, Proxy and Migrations are new server surface, not a reskin. Ship the reskin and regroup first, then the new pages one at a time.
- **Restore from a browser** is dangerous. It needs a fresh two-step code, a typed confirmation, a safety backup first, and likely the same 404 rules as the rest of Controls.
- **Contrast**: teal on the cool grey and the dark shell need the theme test. The values in the mockup are chosen for AA, but they are not yet tested.
- **Drift**: if `styles.css` class names change, Controls changes with them. That is the point, but it needs the Controls tests (`tests/controls*.test.ts`) updated for the new markup.
- **Muscle memory**: old URLs and sidebar positions move, so keep redirects for a release.
- **Density versus touch**: 36px rows are fine with a mouse. On phone width the tables scroll sideways inside their cards. Check this with real data volumes (users, audit).
