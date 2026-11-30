// The app shell (docs/internal/ui-design/design.md section 4): one top bar across the window with the Evlet brand,
// a pipe and the Workspace switcher at its left (as wide as the sidebar), then at its right the search button (its
// palette holds the Explorer button, docs/reference/ui-shell.md#top-bar-search-and-explorer), recent records, notifications and
// shortcuts; the breadcrumb is a small line above each page's title (ctx.crumbBar); under it the sidebar with the workspace's collapsible sections of shortcuts (app/workspaces.ts),
// the account area and an edge button that collapses it, beside one scrolling view. At 1220 px and under, the
// sidebar and the switcher leave the page so the main column keeps its width: a menu button at the top bar's left
// opens them as a drawer, the Evlet brand at its top, then the switcher, then the navigation.

import { html, listen, read, when, type Child } from '../dom';
import { cell, derive, effect, untrack } from '../reactive';
import { Icon, IconButton, IconTile, Key } from '../ui/base';
import { tooltip } from '../ui/tooltip';
import { mountToasts, openPopover, Menu, closePopover, type MenuItem } from '../ui/layers';
import { Lockup, Logo } from './login';
import { resolveTheme, systemScheme } from '../ui/theme';
import { docsOn, goSettings, type AppContext } from './context';
import { canChangePassword, displayName, openPasswordDialog, PersonMark } from './settings';
import { InboxButton } from './inbox';
import { RecentsButton } from './recents';
import { rememberAppPage } from './last-page';
import { rootModels } from './meta';
import { activeShortcut, badgeText, BADGE_EVERY, chosenWorkspace, homeWorkspace, modelCounts, navBadges, workspaceNav, workspacesVersion,
  type NavBadge, type NavSection, type NavShortcut, type Workspace } from './workspaces';
import { openService } from './prompts';
import { customizeAccess, openWorkspaceEditor } from './workspace-editor';
import { openExplorer } from './explorer';
import { SHELL_ICONS } from './nav-icons';
import { openShortcutSheet } from './shortcuts';
import { formatKeys, withShortcut } from '../ui/shortcuts';
import { InstallOffer } from './pwa';

/** At this width and under the sidebar is a drawer (ui/styles.css has the same breakpoint). */
export const NAV_DRAWER = '(max-width: 1220px)';
const navMedia = () => { try { return window.matchMedia?.(NAV_DRAWER) ?? null; } catch { return null; } };

export function Shell(ctx: AppContext, view: () => Child): HTMLElement {
  const { prefs, router } = ctx;
  const mobileOpen = cell(false, { name: 'shell.mobileOpen' });
  // The window is narrow enough for the drawer: the collapsed rail is a wide-window choice only.
  const media = navMedia();
  const narrow = cell(Boolean(media?.matches), { name: 'shell.narrow' });
  media?.addEventListener?.('change', event => { narrow.set(event.matches); if (!event.matches) mobileOpen.set(false); });
  const collapsed = derive(() => prefs.collapsed.get() && !narrow.get());
  const route = router.route;
  const models = rootModels(ctx.schema);
  const application = ctx.session.application ?? {};
  const appName = application.playground ? 'Playground' : application.name || 'Evlet';
  // The theme button flips what the page shows now; from "system" it becomes an explicit choice.
  const device = systemScheme();
  const dark = () => resolveTheme(ctx.me.get()?.prefs.theme ?? 'system', device.get()) === 'dark';
  const flipTheme = () => ctx.toggleTheme();
  // Close the drawer and any menu when the page changes.
  effect(() => { route.get(); mobileOpen.set(false); closePopover(); });
  // Remember the page, so Back to app in Controls returns to it.
  effect(() => { route.get(); rememberAppPage(ctx.user.username, window.location.pathname + window.location.search, appName); });

  ctx.toggleSidebar = () => { if (narrow.peek()) mobileOpen.set(!mobileOpen.peek()); else prefs.collapsed.set(!prefs.collapsed.peek()); };

  const navItem = (props: { href: string; icon: string; tint?: any; label: string; active: () => boolean; count?: Child }) => {
    const item = html`<a class="nav-item" class:active=${props.active} aria-current=${() => props.active() ? 'page' : null} href=${props.href}>
      ${Icon(props.icon, { tint: props.tint })}<span class="lbl">${props.label}</span>${props.count ?? null}</a>` as HTMLElement;
    tooltip(item, () => collapsed.get() ? props.label : null, 'right');
    return item;
  };
  // Record counts beside each model, when the person turned them on in Settings.
  const counts = modelCounts(ctx);
  // Only turning counts on fetches them; saving other preferences does not.
  const showCounts = derive(() => Boolean(ctx.me.get()?.prefs.counts));
  effect(() => {
    if (!showCounts.get()) return;
    for (const model of models) void ctx.api.list(model.name, { limit: 1 }).then(page => counts.set({ ...counts.peek(), [model.name]: page.total }), () => {});
  });
  const countOf = (item: NavShortcut) => () => {
    const value = item.model && ctx.me.get()?.prefs.counts ? counts.get()[item.model] : undefined;
    return value === undefined ? null : html`<span class="count">${value > 999 ? `${(value / 1000).toFixed(1)}k` : String(value)}</span>`;
  };

  // Workspaces: the switcher picks one, and the sidebar shows its sections and shortcuts.
  // Saving a workspace override hands the shell the schema's new list (workspacesVersion), and the sidebar follows.
  const version = workspacesVersion(ctx);
  const nav = derive(() => { version.get(); return workspaceNav(ctx.schema.schema, { list: (model, query) => router.href('list', { model }, query ?? {}), report: report => router.href('report', { report }) }, appName); });
  // Opening a page of another workspace (a link, Back, the palette) keeps the sidebar as it is: only the switcher
  // and the breadcrumb's workspace crumb change it. Kept per browser tab; a fresh tab opens on the page's workspace.
  const chosen = chosenWorkspace(ctx.user.username, nav.peek(), route.peek()?.url ?? window.location.pathname + window.location.search,
    prefs.cell<string>('nav.workspace', ''));
  const here = derive(() => { const now = route.get(); return now ? activeShortcut(nav.get(), now.url, chosen.get()) : null; });
  const current = derive(() => nav.get().workspaces.find(workspace => workspace.key === chosen.get()) ?? nav.get().workspaces[0] ?? null);
  // Open or closed sections, per person on this device; a section is open until closed.
  const closed = prefs.cell<Record<string, boolean>>('nav.closed', {});
  const sectionId = (workspace: Workspace, section: NavSection) => `${workspace.key}.${section.key}`;
  const isOpen = (workspace: Workspace, section: NavSection) => !closed.get()[sectionId(workspace, section)];
  const toggleSection = (workspace: Workspace, section: NavSection) => {
    const id = sectionId(workspace, section), next = { ...closed.peek() };
    if (next[id]) delete next[id]; else next[id] = true;
    closed.set(next);
  };
  // Badges: the bounded counts of the shortcuts that declare a badge filter, asked once the sidebar shows a
  // workspace, and again on navigation at most every 30 seconds. Reads only; a failure shows no badge.
  const badges = navBadges(ctx);
  const asked = new Map<string, number>();
  const askBadges = (workspace: Workspace | null) => {
    if (!workspace || !workspace.sections.some(entry => entry.items.some(item => item.badge))) return;
    const last = asked.get(workspace.key);
    if (last !== undefined && Date.now() - last < BADGE_EVERY) return;
    asked.set(workspace.key, Date.now());
    void ctx.api.request<{ badges: Record<string, NavBadge> }>('GET', `/api/_nav/badges?workspace=${encodeURIComponent(workspace.key)}`)
      .then(answer => badges.set({ ...badges.peek(), [workspace.key]: answer.data.badges ?? {} }), () => {});
  };
  effect(() => { route.get(); const workspace = current.get(); untrack(() => askBadges(workspace)); });
  const badgeOf = (workspace: Workspace, item: NavShortcut) => () => {
    const badge = badges.get()[workspace.key]?.[item.key], text = badgeText(badge);
    if (text === null) return null;
    const element = html`<span class="nav-badge num">${text}</span>` as HTMLElement;
    if (badge?.partial && !badge.more) element.title = 'Among the latest 1,000';
    return element;
  };
  // A new-tab item ends with the open-externally icon.
  const outIcon = () => Icon('external-link', { size: 'xs', className: 'nav-out' });
  const linkTo = (item: NavShortcut, className: string, inside: Child[], active: () => boolean) => {
    // An endpoint's prompt opens over the page; a new-tab item (an http(s) address by default) opens in a new tab.
    const link = (item.api ? html`<button type="button" class=${className} data-kind=${item.kind} on:click=${() => void openService(item.api!)}>${inside}</button>`
      : item.external ? html`<a class=${className} data-kind=${item.kind} href=${item.href} target="_blank" rel="noopener external">${inside}${outIcon()}</a>`
      : html`<a class=${className} data-kind=${item.kind} class:active=${active} aria-current=${() => active() ? 'page' : null} href=${item.href}>${inside}</a>`) as HTMLElement;
    tooltip(link, () => collapsed.get() ? item.label : null, 'right');
    return link;
  };
  const activeItem = (item: NavShortcut) => () => here.get()?.item.key === item.key && here.get()?.workspace.key === current.get()?.key;
  // A child: its icon in the parent's colour, its label, then its badge (or its record count, when turned on).
  const shortcut = (workspace: Workspace, item: NavShortcut) => {
    const badge = item.badge ? badgeOf(workspace, item) : null;
    const inside = [Icon(item.icon, { size: 'sm', className: 'nav-ic' }), html`<span class="lbl">${item.label}</span>`,
      badge ? () => read(badge) ?? (countOf(item) as () => Child)() : countOf(item)];
    return linkTo(item, 'nav-item nav-sc', inside, activeItem(item));
  };
  // A parent's icon on a tile in its colour.
  const tile = (entry: NavSection) => html`<span class=${`nav-tile b-${entry.tint ?? 'slate'}`}>${Icon(entry.icon, { size: 'sm' })}</span>`;
  const section = (workspace: Workspace, entry: NavSection) => {
    const id = `ev-nav-${sectionId(workspace, entry).replace(/[^a-z0-9_-]/gi, '-')}`;
    const holdsPage = () => here.get()?.section.key === entry.key && here.get()?.workspace.key === workspace.key && current.get()?.key === workspace.key;
    // A link parent opens its one item: the tile, the label, and the open-externally icon when it opens a new tab.
    // A parent whose one child has its own name ("Customers" holding Customers) is drawn the same way: one row, not two.
    const [only] = entry.items;
    const sameName = entry.items.length === 1 && only.label.trim().toLowerCase() === entry.label.trim().toLowerCase();
    if (entry.link || sameName) return html`<div class="nav-sec nav-par-link" style:--nav-tint=${`var(--t-${entry.tint ?? 'slate'})`}>${linkTo(entry.items[0], 'nav-item nav-par',
      [tile(entry), html`<span class="lbl">${entry.label}</span>`], activeItem(entry.items[0]))}</div>`;
    return html`<div class="nav-sec" class:open=${() => isOpen(workspace, entry)} class:on=${holdsPage} style:--nav-tint=${`var(--t-${entry.tint ?? 'slate'})`}>
      <button type="button" class="nav-sec-h" aria-expanded=${() => String(isOpen(workspace, entry))} aria-controls=${id} on:click=${() => toggleSection(workspace, entry)}>
        ${tile(entry)}<span class="lbl">${entry.label}</span>${Icon('chevron-right', { size: 'xs', className: 'nav-sec-chev' })}</button>
      <div class="nav-sec-items" id=${id} role="group" aria-label=${entry.label}>${entry.items.map(item => shortcut(workspace, item))}</div></div>`;
  };
  // The workspace's parents under their section titles: bold, in capitals, never collapsing. A parent outside a section
  // has no title above it.
  const sections = (workspace: Workspace) => {
    const out: Child[] = [];
    let title: string | null = null;
    for (const entry of workspace.sections) {
      const key = entry.title?.key ?? null;
      if (key !== title && entry.title) out.push(html`<div class="nav-title" role="heading" aria-level="2">${entry.title.label}</div>`);
      title = key;
      out.push(section(workspace, entry));
    }
    return out;
  };
  // Home: directly under the switcher, above every section, with no title or parent.
  const homeItem = (workspace: Workspace) => workspace.home ? linkTo(workspace.home, 'nav-item nav-par nav-home',
    [html`<span class="nav-tile b-slate">${Icon(workspace.home.icon, { size: 'sm' })}</span>`, html`<span class="lbl">${workspace.home.label}</span>`],
    activeItem(workspace.home)) : null;
  // The one account area, at the bottom of the sidebar. Its menu follows the Settings design order.
  const settings = ctx.me;
  const fullName = () => settings.get()?.profile.full_name || ctx.user.username;
  const userMenu = (anchor: HTMLElement) => openPopover(anchor, close => {
    const me = settings.peek();
    const page = (label: string, icon: string, target: string): MenuItem => ({ label, icon, onSelect: () => void goSettings(router, target) });
    const items: MenuItem[] = me ? [
      page('Your profile', SHELL_ICONS.account, 'profile'), ...(me.portal ? [] : [page('Appearance', 'sun', 'appearance')]), page('Sign-in & security', 'lock', 'security'),
      ...(canChangePassword(me) ? [{ label: 'Change password', icon: 'lock', onSelect: () => openPasswordDialog(ctx.api, settings) }] : []),
      ...(me.portal ? [] : [{ label: dark() ? 'Light theme' : 'Dark theme', icon: dark() ? 'sun' : 'moon', onSelect: flipTheme }]),
      'separator', page('All settings', SHELL_ICONS.settings, me.last_page || 'profile'),
      ...(me.controls ? ['separator' as const, { label: 'Controls', icon: SHELL_ICONS.controls, hint: '↗', onSelect: () => { window.open('/controls', '_blank', 'noopener'); } }] : []),
      'separator',
    ] : [];
    return html`<div class="me-head">${PersonMark(fullName, () => Boolean(settings.get()?.profile.photo), ctx.photo, 'lg')}<span class="me-who"><strong>${fullName}</strong>
      <small>${() => settings.get()?.profile.email || ctx.user.role}</small></span></div>${Menu([...items, { label: 'Sign out', icon: 'log-out', onSelect: () => void ctx.signOut() }], close)}`;
  }, { label: 'Account' });

  const me = html`<button type="button" class="me" aria-haspopup="menu" aria-expanded="false" aria-label=${`Account: ${ctx.user.username}`}
    on:click=${(event: MouseEvent) => userMenu(event.currentTarget as HTMLElement)}>${PersonMark(() => displayName(settings.get(), ctx.user.username), () => Boolean(settings.get()?.profile.photo), ctx.photo)}
    <div style="min-width:0"><div class="n">${() => displayName(settings.get(), ctx.user.username)}</div><div class="e">${() => settings.get()?.profile.title || ctx.user.role}</div></div>
    ${Icon('chevrons-up-down', { size: 'xs', className: 'me-chev' })}</button>` as HTMLElement;

  // The Workspace switcher, in the top bar after the brand: the current workspace; it opens a menu below it,
  // left-aligned, with one row per workspace (the current one checked), then Customize for people with access.
  const pickWorkspace = (workspace: Workspace) => {
    // The workspace is chosen once its first page is open: until then the old page would pick its own workspace back.
    const first = workspace.sections.flatMap(entry => entry.items).find(item => item.href && !item.api && !item.external);
    if (first) void router.navigate(first.href).then(opened => { if (opened) chosen.set(workspace.key); });
    else chosen.set(workspace.key);
  };
  const workspaceMenu = (anchor: HTMLElement) => openPopover(anchor, close => {
    const access = customizeAccess(ctx);
    const rows = nav.peek().workspaces.map(workspace => html`<button type="button" class="mi ws-item" class:on=${() => current.get() === workspace}
      role="menuitemradio" tabindex="-1" aria-checked=${() => current.get() === workspace ? 'true' : 'false'} on:click=${() => { close(); pickWorkspace(workspace); }}>
      ${Icon(workspace.icon, { size: 'sm', tint: workspace.tint })}<span class="ws-name">${workspace.label}</span>
      ${() => current.get() === workspace ? Icon('check', { size: 'sm', className: 'ws-check' }) : null}</button>` as HTMLButtonElement);
    // Admins and roles with "Customize workspaces" edit the site's workspaces from here.
    const customize = () => access.get() ? [html`<hr role="separator">`, html`<button type="button" class="mi ws-edit" role="menuitem" tabindex="-1"
      on:click=${() => { close(); openWorkspaceEditor(ctx, current.peek()?.key ?? null); }}>${Icon(SHELL_ICONS.customize, { size: 'sm' })}<span>Customize</span></button>`] : null;
    const list = html`<div class="menu" role="none">${rows}${customize}</div>` as HTMLElement;
    // Arrow keys move through the rows and Customize, wrapping at either end; Home and End jump; Enter picks.
    list.addEventListener('keydown', event => {
      const items = [...list.querySelectorAll<HTMLButtonElement>('.mi')];
      const at = items.indexOf(document.activeElement as HTMLButtonElement);
      const next = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: items.length - 1 }[event.key];
      if (next === undefined || !items.length) return;
      event.preventDefault();
      items[(next + items.length) % items.length].focus();
    });
    queueMicrotask(() => (rows.find(row => row.classList.contains('on')) ?? rows[0])?.focus());
    return list;
  }, { label: 'Workspace', role: 'menu', className: 'ws-pop', align: 'left' });
  const wsLabel = () => current.get()?.label ?? appName;
  const wsTip = () => `Workspace: ${wsLabel()}`;
  // The current workspace's icon on a small tile in its colour, before its name, as in its menu.
  const wsTile = () => { const workspace = current.get(); return workspace
    ? html`<span class=${`as-tile b-${workspace.tint ?? 'slate'}`} aria-hidden="true">${Icon(workspace.icon, { size: 'sm' })}</span>` : null; };
  const workspaceSwitch = () => html`<button type="button" class="app-switch" aria-haspopup="menu" aria-expanded="false" aria-label=${wsTip}
    on:click=${(event: MouseEvent) => workspaceMenu(event.currentTarget as HTMLElement)}
    ref=${(el: HTMLElement) => tooltip(el, wsTip)}>${wsTile}<span class="as-text"><b>${wsLabel}</b></span>${Icon('chevrons-up-down', { size: 'xs', className: 'as-chev' })}</button>` as HTMLElement;
  const appSwitch = workspaceSwitch();
  // The brand at the top bar's left, as on the sign-in page: the evlet.io lockup (its white-wordmark file in
  // dark themes); the collapsed sidebar shows the mark alone. The drawer's head draws the same brand.
  const brandMark = () => html`<div class="brand">${Lockup()}${Logo('Evlet')}</div>`;
  const brand = brandMark();

  // The Workspace switcher sits at the top of the sidebar, above Home; the drawer's head adds the brand above it.
  const sidebar = html`<aside class="sidebar" id="ev-sidebar" aria-label="Main navigation">
    <div class="side-head">${brandMark()}${appSwitch}</div>
    <div class="side-body">
      <nav class="nav">
        ${() => { const workspace = current.get(); return workspace ? homeItem(workspace) : null; }}
        ${docsOn(ctx.session) ? navItem({ href: router.href('docs', {}), icon: SHELL_ICONS.docs, tint: 'slate', label: 'Docs', active: () => ['docs', 'topic'].includes(route.get()?.name ?? '') }) : null}
        ${() => ctx.eva.get() ? navItem({ href: router.href('eva', {}), icon: SHELL_ICONS.eva, tint: 'violet', label: 'Eva', active: () => ['eva', 'evaChat', 'evaTasks'].includes(route.get()?.name ?? ''),
          count: () => ctx.eva.get()?.pending_approvals ? html`<span class="badge" title="Waiting for your approval">${ctx.eva.get()!.pending_approvals}</span>` : null }) : null}
        ${() => { const workspace = current.get(); return workspace ? html`<div class="nav-secs">${sections(workspace)}</div>` : null; }}
      </nav>
      ${ctx.dev ? html`<div class="side-bottom"><a class="nav-item" href=${ctx.libraryHref} rel="external" ref=${(el: HTMLElement) => tooltip(el, () => collapsed.get() ? 'Library' : null, 'right')}>
        ${Icon('layers', { tint: 'violet' })}<span class="lbl">Library</span></a></div>` : null}
      <div class="side-foot">${me}${when(() => Boolean(ctx.me.get() && !ctx.me.get()!.portal), () => html`<button type="button" class="icon-btn theme-btn"
        aria-label=${() => dark() ? 'Switch to light theme' : 'Switch to dark theme'} on:click=${flipTheme}
        ref=${(el: HTMLElement) => tooltip(el, () => dark() ? 'Light theme' : 'Dark theme')}>${() => Icon(dark() ? 'sun' : 'moon')}</button>`)}</div>
    </div></aside>` as HTMLElement;

  // The first crumb names the workspace the page belongs to (the first declared one holding it); clicking it shows
  // that workspace in the sidebar, the page staying open.
  const pageWorkspace = derive(() => { const now = route.get(); return now ? homeWorkspace(nav.get(), now.url) : null; });
  // Its address is the page's own: opened in a new tab, the page shows in its workspace there too. When the page's
  // next crumb has the workspace's name (a report's "Reports", a record's list), the two are one crumb: it opens
  // that crumb's page and shows the workspace once the page is open.
  const workspaceCrumb = (workspace: Workspace, to?: string) => html`<a class="ws-crumb" href=${() => to ?? route.get()?.url ?? '#'}
    on:click=${(event: MouseEvent) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return;
      event.preventDefault();
      if (to) void router.navigate(to).then(opened => { if (opened) chosen.set(workspace.key); });
      else chosen.set(workspace.key);
    }}>${workspace.label}</a>` as HTMLElement;
  // "Sales / Invoices / INV-0102": links, slashes, and the page itself last. Phones keep the last two crumbs.
  const crumbs = () => {
    const workspace = pageWorkspace.get(), all = ctx.crumbs.get();
    const merged = workspace && all.length > 1 && all[0].label === workspace.label ? all[0] : null;
    // A later crumb that only repeats the workspace (a report group named like it) is left out: "Sales / Reports / Invoice register".
    const list = (merged ? all.slice(1) : all).filter((crumb, index, rest) => !workspace || index === rest.length - 1 || crumb.label !== workspace.label);
    const items: HTMLElement[] = [...(workspace && list.length ? [workspaceCrumb(workspace, merged?.href)] : []), ...list.map((crumb, index, all) => (index === all.length - 1
      ? html`<span class="cur" aria-current="page">${crumb.label}</span>` : html`<a href=${crumb.href ?? '#'}>${crumb.label}</a>`) as HTMLElement)];
    return items.flatMap((item, index) => {
      const far = index < items.length - 2;
      if (far) item.classList.add('hide-sm');
      return index === items.length - 1 ? [item] : [item, html`<span class=${far ? 'sep hide-sm' : 'sep'} aria-hidden="true">/</span>`];
    });
  };
  // The breadcrumb is a small line in the main area, directly above the page's title (docs/reference/ui-shell.md#breadcrumb):
  // each page with a title places it there; a record in a side panel has none.
  ctx.crumbBar = () => html`<nav class="crumbs page-crumbs" aria-label="Breadcrumbs" hidden=${() => !ctx.crumbs.get().length}>${crumbs}</nav>`;
  // Search: one button that opens the palette (docs/reference/ui-shell.md#top-bar-search-and-explorer); the Explorer button is
  // inside the palette's search field.
  const searchPart = html`<button type="button" class="ts-search" aria-label="Search" aria-keyshortcuts="Meta+K Control+K" on:click=${() => ctx.openPalette()}
    ref=${(el: HTMLElement) => tooltip(el, withShortcut('Search', 'Mod+K'))}>${Icon(SHELL_ICONS.search, { size: 'sm' })}<span class="ts-text">Search</span>${Key(formatKeys('Mod+K'))}</button>` as HTMLElement;
  const searchBox = html`<div class="top-search">${searchPart}</div>`;
  const topbar = html`<header class="topbar">
    <span class="nav-menu-btn">${IconButton({ icon: SHELL_ICONS.menu, tip: 'Menu', onClick: () => ctx.toggleSidebar() })}</span>
    <div class="top-left">${brand}</div>
    <div class="top-actions">
      ${searchBox}
      ${RecentsButton(ctx, models)}
      ${when(() => Boolean(ctx.me.get() && !ctx.me.get()!.portal), () => InboxButton(ctx))}
      <span class="desktop-only">${IconButton({ icon: SHELL_ICONS.help, tip: 'Shortcuts  ?', onClick: () => openShortcuts(docsOn(ctx.session)) })}</span>
    </div></header>` as HTMLElement;

  // Collapse and expand from a small button on the sidebar's edge, just above the account card.
  const edge = html`<button type="button" class="side-edge desktop-only" aria-controls="ev-sidebar" aria-expanded=${() => String(!collapsed.get())}
    aria-label=${() => collapsed.get() ? 'Expand sidebar' : 'Collapse sidebar'} on:click=${() => ctx.toggleSidebar()}
    ref=${(el: HTMLElement) => tooltip(el, () => collapsed.get() ? 'Expand  [' : 'Collapse  [', 'right')}>${() => Icon(collapsed.get() ? 'chevron-right' : 'chevron-left', { size: 'xs' })}</button>` as HTMLElement;

  const shell = html`<div class="app" class:collapsed=${collapsed} class:mobile-open=${mobileOpen} class:compact=${() => (ctx.me.get()?.prefs.density ?? prefs.density.get()) === 'compact'}
    class:large=${() => ctx.me.get()?.prefs.text === 'large'}>
    <a class="skip-link" href="#ev-view" on:click=${(event: Event) => { event.preventDefault(); document.getElementById('ev-view')?.focus(); }}>Skip to content</a>
    ${topbar}${sidebar}${edge}<div class="main">${InstallOffer()}<main class="view" id="ev-view" tabindex="-1">${view}</main></div>
    <div class="scrim ev-side-scrim" class:show=${mobileOpen} on:click=${() => mobileOpen.set(false)}></div></div>` as HTMLElement;
  const menuButton = topbar.querySelector<HTMLButtonElement>('.nav-menu-btn button');
  menuButton?.setAttribute('aria-controls', 'ev-sidebar');
  effect(() => menuButton?.setAttribute('aria-expanded', String(mobileOpen.get())));
  // Esc closes the drawer (after any menu or dialog over it).
  listen(document, 'keydown', event => {
    if ((event as KeyboardEvent).key !== 'Escape' || !mobileOpen.peek() || document.querySelector('.modal-wrap.show,.drawer.show,.pop.show:not([hidden]):not(.rt-mentions)')) return;
    event.preventDefault(); mobileOpen.set(false); menuButton?.focus();
  });
  listen(document, 'keydown', event => keys(ctx, event as KeyboardEvent));
  mountToasts();
  return shell;
}

// ---------- keyboard ----------

let pendingG = 0;
function keys(ctx: AppContext, event: KeyboardEvent) {
  const mod = event.metaKey || event.ctrlKey;
  if (mod && event.key.toLowerCase() === 'k') { event.preventDefault(); ctx.openPalette(); return; }
  const active = document.activeElement as HTMLElement | null;
  const typing = !!active && (/INPUT|TEXTAREA|SELECT/.test(active.tagName) || active.isContentEditable);
  if (typing || mod || event.altKey || event.defaultPrevented || document.querySelector('.modal-wrap.show,.drawer.show')) return;
  const key = event.key.toLowerCase();
  if (pendingG && Date.now() - pendingG < 900) {
    pendingG = 0;
    if ((key === 'd' || key === 'h') && docsOn(ctx.session)) { event.preventDefault(); void ctx.router.go('docs', {}); }
    else if (key === 'e') { event.preventDefault(); void openExplorer(ctx); }
    return;
  }
  if (key === 'g') { pendingG = Date.now(); return; }
  if (event.key === '[') { event.preventDefault(); ctx.toggleSidebar(); return; }
  if (event.key === '?') { event.preventDefault(); openShortcuts(docsOn(ctx.session)); return; }
  if (event.key === '/') { const input = ctx.pageSearch.peek(); if (input?.isConnected) { event.preventDefault(); input.focus(); } return; }
  if (key === 'c') { const create = ctx.createHere.peek(); if (create) { event.preventDefault(); create(); } }
}

/** The shortcuts that work everywhere: the ? sheet and the Docs topic Keyboard shortcuts. */
export const SHORTCUTS: Array<[string, string]> = [
  ['⌘K or Ctrl K', 'Search and commands'], ['C', 'Create in the current list'], ['/', 'Focus the page search'], ['G then D', 'Go to Docs'], ['G then E', 'Open the Explorer'],
  ['[', 'Toggle the sidebar'], ['?', 'Shortcuts'], ['⌘ Enter', 'Save a form or dialog'], ['Esc', 'Close the top layer, then clear the selection'],
];

export function openShortcuts(docs = true) {
  const shown = SHORTCUTS.filter(([, what]) => docs || what !== 'Go to Docs');
  return openShortcutSheet(shown);
}
