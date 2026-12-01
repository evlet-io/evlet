// Controls (/controls): the locked admin pages of the instance, served on the primary host to roles
// that open Controls. Overrides (permissions, security, settings) are drafts behind the change bar; instance
// data (users, roles, hosts, sites) saves at once. The server checks access on every route.
//
// It is built from the Evlet stylesheet and components, with its own theme (theme.css: a teal system accent,
// a graphite strip and rail) so it reads as the control panel of the system, not another model page.
//
//   const router = controlsRouter();
//   router.start();
//   mount(element, () => Controls({ router }));

import { html, match, when, type Child } from '../dom';
import { ApiError } from '../api';
import { backToApp } from '../app/last-page';
import { cell, derive, effect, onCleanup, type Cell } from '../reactive';
import { createRouter, type Router } from '../router';
import { Avatar, Button, EmptyState, Icon, StatusPill } from '../ui/base';
import { copyText, DialogFooter, mountToasts, openModal, toast } from '../ui/layers';
import { formatKeys, keyMatches } from '../ui/shortcuts';
import { applyTheme, currentTheme, resolveTheme } from '../ui/theme';
import { ControlsClient, type Attention, type ControlsState } from './client';
import './controls.css';
import './theme.css';
import './shell.css';
import { describe, Drafts, ipAllowed } from './drafts';
import { UsersPage } from './people';
import { RolesPage, SecurityPage } from './access';
import { ModelsPage } from './models';
import { NamingPage } from './naming';
import { PeriodsPage } from './periods';
import { PrintsPage } from './prints';
import { CurrenciesPage } from './currencies';
import { AppsPage, AuditPage, AuditRows, JobsPage, OverridesPage, ProxyPage, RoutingPage } from './system';
import { ConnectorsPage, EmailPage } from './connections';
import { McpPage } from './ai';
import { EvaSettingsPage, UsagePage } from './eva';
import { ToolLogPage } from './log';
import { ApiKeysPage, SettingsPage } from './config';
import { SitesPage } from './sites';
import { BackupsPage, SystemPage } from './runtime';

export const ROUTES = {
  overview: '/controls', attention: '/controls/attention',
  users: '/controls/users', roles: '/controls/roles', permissions: '/controls/permissions', security: '/controls/security',
  settings: '/controls/settings', overrides: '/controls/overrides',
  apps: '/controls/apps', models: '/controls/models', naming: '/controls/naming', periods: '/controls/periods', prints: '/controls/prints', currencies: '/controls/currencies',
  routing: '/controls/routing', sites: '/controls/sites', proxy: '/controls/proxy', jobs: '/controls/jobs', backups: '/controls/backups',
  eva: '/controls/eva', mcp: '/controls/mcp', usage: '/controls/usage', connectors: '/controls/connectors', email: '/controls/email', keys: '/controls/keys',
  audit: '/controls/audit', log: '/controls/log', system: '/controls/system',
} as const;
export type ControlsRoute = keyof typeof ROUTES;
export type ControlsRouter = Router<typeof ROUTES>;
export const controlsRouter = (options: { window?: Window } = {}): ControlsRouter => createRouter(ROUTES, options);

export interface ControlsContext {
  api: ControlsClient;
  router: ControlsRouter;
  state: Cell<ControlsState>;
  drafts: Drafts;
  /** Read the state and the saved overrides again; drafts that still differ stay. */
  reload(): Promise<void>;
  saveDrafts(): Promise<void>;
}

/** A rail item: its route, label and icon, and the routes it shows as tabs (one rail item, several pages). */
export interface NavItem { id: ControlsRoute; label: string; icon: string; group: string; tabs?: Array<[ControlsRoute, string]> }
const item = (group: string) => (id: ControlsRoute, label: string, icon: string, tabs?: Array<[ControlsRoute, string]>): NavItem => ({ id, label, icon, group, tabs });
const top = item(''), people = item('People & access'), config = item('Configuration'), infra = item('Infrastructure'),
  ai = item('AI & integrations'), logs = item('Audit & logs'), system = item('System');

/** The section rail, in groups. Every route belongs to one item; Permissions is the Roles & permissions page. */
export const NAV: Array<[string, NavItem[]]> = [
  ['', [top('overview', 'Overview', 'layout-grid'), top('attention', 'Needs attention', 'triangle-alert')]],
  ['People & access', [people('users', 'Users', 'users'), people('roles', 'Roles & permissions', 'list-checks'), people('security', 'Sign-in & security', 'shield')]],
  ['Configuration', [config('settings', 'Settings', 'sliders-horizontal'), config('overrides', 'Overrides', 'file-text'),
    config('apps', 'Apps & models', 'package', [['apps', 'Apps'], ['models', 'Models'], ['naming', 'Naming'], ['periods', 'Periods'], ['prints', 'Print designs'], ['currencies', 'Currencies']])]],
  ['Infrastructure', [infra('routing', 'Hosts & routing', 'globe'), infra('sites', 'Sites', 'layers'), infra('proxy', 'Proxy & TLS', 'lock'),
    infra('jobs', 'Jobs', 'clock'), infra('backups', 'Backups', 'hard-drive')]],
  ['AI & integrations', [ai('eva', 'AI & MCP', 'bot', [['eva', 'Eva'], ['mcp', 'MCP'], ['usage', 'Usage']]),
    ai('connectors', 'Connectors & email', 'link', [['connectors', 'Connectors'], ['email', 'Email']]), ai('keys', 'API keys', 'key')]],
  ['Audit & logs', [logs('audit', 'Audit log', 'activity'), logs('log', 'Tool log', 'terminal')]],
  ['System', [system('system', 'System', 'server')]],
];
const ITEMS = NAV.flatMap(([, items]) => items);
const ALIASES: Partial<Record<ControlsRoute, ControlsRoute>> = { permissions: 'roles' };

/** The rail item a route belongs to: its own, or the item whose tabs hold it. */
export function navItem(route: string): NavItem {
  const name = ALIASES[route as ControlsRoute] ?? route;
  return ITEMS.find(entry => entry.id === name || entry.tabs?.some(([id]) => id === name)) ?? ITEMS[0];
}

/** The route the shell shows now, for the page header (kicker, icon, tabs) the pages render through Head. */
const here = cell<ControlsRoute>('overview', { name: 'controls.route' });
let shellRouter: ControlsRouter | null = null;

export { stamp, plural, Callout } from '../ui/settings-helpers';
import { stamp, plural } from '../ui/settings-helpers';

/**
 * The page header in Controls: where it is (group / section, in mono), the section's icon and title, the actions,
 * the lede, and the section's tabs when it has several pages. A page with tabs shows the section's title; the
 * tab names the page.
 */
export function Head(title: string, sub: string, actions: Child = null, extra: Child = null): HTMLElement {
  const section = navItem(here.peek());
  const router = shellRouter;
  const tabs = section.tabs;
  return html`<div>
    <p class="ctl-kicker">${section.group || 'Controls'}<span aria-hidden="true">/</span><b>${section.label}</b></p>
    <div class="ph"><span class="ph-icon">${Icon(section.icon)}</span><h1 tabindex="-1">${tabs ? section.label : title}${extra}</h1>
      <span class="grow"></span><div class="ph-actions">${actions}</div></div>
    ${sub ? html`<p class="ctl-lede">${sub}</p>` : null}
    ${tabs && router ? html`<div class="tabs ctl-pagetabs" role="tablist" aria-label=${section.label}>${tabs.map(([id, label]) => html`<button type="button" role="tab"
      class:on=${() => here.get() === id} aria-selected=${() => String(here.get() === id)} on:click=${() => void router.go(id, {})}>${label}</button>`)}</div>` : null}
  </div>` as HTMLElement;
}

type Phase = 'loading' | 'ready' | 'denied' | 'failed';

/**
 * Changes in Controls need a two-step code at most every 10 minutes. This dialog asks for one and resolves
 * once the server accepts it, so the change that asked is sent again; Cancel rejects and the change is not made.
 */
export function askForCode(api: ControlsClient): Promise<void> {
  return new Promise((resolve, reject) => {
    const code = cell(''), error = cell(''), busy = cell(false);
    let accepted = false;
    const submit = async (close: () => void) => {
      const value = code.peek().trim();
      if (!value) { error.set('Enter a code from your app, or a backup code.'); return; }
      busy.set(true);
      try {
        await api.verifyCode(value);
        accepted = true;
        close();
        resolve();
      } catch (failure) {
        error.set(failure instanceof ApiError ? Object.values(failure.fields ?? {})[0] ?? failure.message : 'Try again.');
      } finally { busy.set(false); }
    };
    let close = () => {};
    close = openModal({ title: 'Enter your two-step code', narrow: true, icon: 'lock',
      onClose: () => { if (!accepted) reject(new ApiError('The change was not made. It needs a code from your authenticator app.', 403, 'forbidden')); },
      onSubmit: () => void submit(close),
      body: () => html`<p class="muted ctl-small">Changes in Controls ask for a code from your authenticator app. One code covers your changes for the next 10 minutes.</p>
        <div class="ctl-field"><label for="ctl-verify-code">Code from your app, or a backup code</label>
          <input class="input" id="ctl-verify-code" autocomplete="one-time-code" inputmode="numeric" maxlength="9" prop:value=${code}
            on:input=${(event: Event) => { code.set((event.target as HTMLInputElement).value); error.set(''); }}
            on:keydown=${(event: KeyboardEvent) => { if (event.key === 'Enter') { event.preventDefault(); void submit(close); } }}>
          ${() => error.get() ? html`<span class="ctl-err" role="alert">${error.get()}</span>` : null}</div>`,
      footer: done => DialogFooter({ cancel: done, submit: { label: 'Confirm', disabled: busy, onClick: () => void submit(done) } }) });
  });
}

export function Controls(options: { router: ControlsRouter; api?: ControlsClient }): Node {
  const { router } = options;
  const api = options.api ?? new ControlsClient();
  api.verify ??= () => askForCode(api);
  const phase = cell<Phase>('loading'), message = cell('');
  const state = cell<ControlsState>(null as unknown as ControlsState, { name: 'controls.state' });
  const drafts = new Drafts(api);
  let alive = true;
  onCleanup(() => { alive = false; });
  // The Controls theme: token overrides on <html> while Controls is shown (theme.css).
  const root = document.documentElement;
  root.classList.add('ev-controls');
  onCleanup(() => root.classList.remove('ev-controls'));

  const reload = async () => {
    const [next, overrides] = await Promise.all([api.state(), api.overrides()]);
    if (!alive) return;
    drafts.load(overrides.items, overrides.version);
    state.set(next);
  };
  const ctx: ControlsContext = { api, router, state, drafts, reload, saveDrafts: () => saveDrafts(ctx) };

  void (async () => {
    try {
      const session = await api.session();
      if (!session.user) { window.location.assign('/login?next=' + encodeURIComponent(window.location.pathname)); return; }
      await reload();
      if (alive) phase.set('ready');
    } catch (failure) {
      if (!alive) return;
      message.set(failure instanceof ApiError ? failure.message : 'Controls could not load.');
      phase.set(failure instanceof ApiError && ['not_found', 'forbidden'].includes(failure.kind) ? 'denied' : 'failed');
    }
  })();

  // Saved changes from another tab or person: reload the metadata when the config version moves.
  if (typeof EventSource !== 'undefined') {
    const source = new EventSource('/api/_events/stream');
    source.addEventListener('evlet', event => {
      try {
        const items = JSON.parse((event as MessageEvent).data).items as Array<{ type?: string; version?: number }>;
        if (items.some(item => item.type === 'config.changed' && item.version !== state.peek()?.instance.version)) void reload();
      } catch { /* a malformed event changes nothing */ }
    });
    onCleanup(() => source.close());
  }
  const leaving = (event: BeforeUnloadEvent) => { if (drafts.changes.peek().length) { event.preventDefault(); event.returnValue = ''; } };
  window.addEventListener('beforeunload', leaving);
  onCleanup(() => window.removeEventListener('beforeunload', leaving));

  return match(phase, {
    loading: () => html`<div class="ev-connecting">${Icon('lock')}<span>Opening Controls…</span></div>`,
    denied: () => html`<div class="ctl-blocked">${EmptyState({ icon: 'lock', tint: 'slate', title: 'This page is not available', text: message,
      action: Button({ label: 'Back to the workspace', onClick: () => window.location.assign('/') }) })}</div>`,
    failed: () => html`<div class="ctl-blocked">${EmptyState({ icon: 'info', tint: 'rose', title: 'Controls could not load', text: message,
      action: Button({ label: 'Try again', onClick: () => window.location.reload() }) })}</div>`,
    ready: () => Shell(ctx),
  });
}

async function saveDrafts(ctx: ControlsContext, confirmed = false) {
  const count = ctx.drafts.changes.peek().length;
  const ips = ctx.drafts.changes.peek().find(change => change.item.key === 'security.controls_ips');
  const client = ctx.state.peek().client;
  if (ips && !confirmed && !ipAllowed(client, (ips.to ?? ips.item.file) as string[])) {
    openModal({ title: 'Lock yourself out of Controls?', icon: 'lock', tint: 'rose', narrow: true,
      body: () => html`<p class="ctl-confirm">Your address, <code>${client || 'unknown'}</code>, is not in the allowed networks. After saving you can't open Controls from here. Someone on an allowed network, or <code>evlet controls grant</code> on the server, can open it again.</p>`,
      footer: close => DialogFooter({ cancel: close, submit: { label: 'Save anyway', variant: 'danger', onClick: () => { close(); void saveDrafts(ctx, true); } } }) });
    return;
  }
  try {
    if (await ctx.drafts.save()) {
      toast(`${plural(count, 'change')} saved`);
      ctx.state.set(await ctx.api.state());
    } else if (ctx.drafts.errors.peek().size) {
      toast('Some changes could not be saved', { tone: 'error' });
      openReview(ctx);
    }
  } catch (failure) {
    toast(failure instanceof ApiError ? failure.message : 'Saving failed. Try again.', { tone: 'error' });
  }
}

// ---------- shell ----------

/** Needs attention items for one rail item: those whose page belongs to it. */
const attentionFor = (s: ControlsState, id: ControlsRoute) => s.attention.filter(entry => navItem(entry.page).id === id).length;

/** The count a rail item carries: [count, warn]. Plain counts are sizes; warn counts are things to fix. */
function railCount(s: ControlsState, id: ControlsRoute): [number, boolean] | null {
  if (id === 'attention') return s.attention.length ? [s.attention.length, true] : null;
  if (id === 'users') return [s.users.active, false];
  if (id === 'jobs' && s.jobs?.failed) return [s.jobs.failed, true];
  const warn = attentionFor(s, id);
  if (warn) return [warn, true];
  if (id === 'overrides' && s.overrides) return [s.overrides, false];
  return null;
}

function Shell(ctx: ControlsContext): HTMLElement {
  const { router, state } = ctx;
  shellRouter = router;
  onCleanup(() => { if (shellRouter === router) shellRouter = null; });
  const route = derive<ControlsRoute>(() => (router.route.get()?.name as ControlsRoute | undefined) ?? 'overview');
  // The old Permissions address opens Roles & permissions on the same role.
  effect(() => {
    if (route.get() === 'permissions') void router.go('roles', {}, router.route.peek()?.query ?? {}, { replace: true });
  });
  const open = cell(false);
  const s = state.peek();
  const section = derive(() => navItem(route.get()));
  let first = true;
  const view = html`<main class="ctl-view" id="ctl-main" tabindex="-1"></main>` as HTMLElement;
  effect(() => {
    here.set(route.get());
    open.set(false);
    // A new page starts at the top, and keyboard and screen reader focus moves to its title.
    if (first) { first = false; return; }
    view.scrollTop = 0;
    queueMicrotask(() => view.querySelector<HTMLElement>('.ph h1')?.focus({ preventScroll: true }));
  });

  // Back to app: a real link to the person's last app page (or the start page), so a plain click
  // leaves Controls in place and Cmd or Ctrl click opens a new tab. It is rel="external" because
  // the app is a separate page, not a Controls route. The href is read again on focus and hover.
  const target = () => backToApp(s.me.username);
  const appName = () => target().app ?? s.apps.find(app => app.frontends?.some(frontend => frontend.realm === 'desk'))?.title ?? 'app';
  const back = html`<a class="ctl-back" href=${target().href} rel="external" title=${`Back to ${appName()}`}
    on:pointerenter=${(event: Event) => { (event.currentTarget as HTMLAnchorElement).href = target().href; }}
    on:focus=${(event: Event) => { (event.currentTarget as HTMLAnchorElement).href = target().href; }}>
    ${Icon('arrow-left', { size: 'sm' })}<span class="ctl-hide-sm">Back to <strong>${appName()}</strong></span></a>` as HTMLAnchorElement;

  const rail = html`<aside class="ctl-rail" id="ctl-rail" aria-label="Controls sections">
    <nav aria-label="Sections">${NAV.map(([group, items]) => html`<div class="ctl-rgroup" role="group" aria-label=${group || 'Controls'}>
      ${group ? html`<div class="ctl-rlabel" aria-hidden="true">${group}</div>` : null}
      ${items.map(entry => html`<a class="ctl-ritem" class:on=${() => section.get().id === entry.id} aria-current=${() => section.get().id === entry.id ? 'page' : null}
        href=${router.href(entry.id, {})}>${Icon(entry.icon, { size: 'sm' })}<span class="lbl">${entry.label}</span>
        ${() => { const count = railCount(state.get(), entry.id); return count === null ? null : html`<span class=${count[1] ? 'cnt warn' : 'cnt'}
          aria-label=${count[1] ? `${count[0]} to look at` : String(count[0])}>${count[0]}</span>`; }}</a>`)}</div>`)}</nav>
    <div class="ctl-rail-foot">${Avatar({ name: s.me.username, size: 'sm' })}
      <div><b>${s.me.username}</b><span>${() => [s.me.role, state.get().two_step ? 'two-step' : ''].filter(Boolean).join(' · ')}</span></div>
      <span class="lock" title="Locked route: primary host only, roles that open Controls">${Icon('lock', { size: 'xs' })}/controls</span></div>
  </aside>` as HTMLElement;

  // Ctrl or Cmd K opens the jump list; Ctrl or Cmd S saves the change bar from anywhere outside a dialog.
  const keys = (event: KeyboardEvent) => {
    if (event.defaultPrevented) return;
    if (keyMatches(event, 'Mod+K')) { event.preventDefault(); openJump(ctx); return; }
    if (keyMatches(event, 'Mod+S') && !document.querySelector('[role="dialog"]')) {
      event.preventDefault();
      if (!event.repeat && ctx.drafts.changes.peek().length) void ctx.saveDrafts();
    }
  };
  document.addEventListener('keydown', keys);
  onCleanup(() => document.removeEventListener('keydown', keys));

  const page = (): Child => {
    switch (route.get()) {
      case 'attention': return AttentionPage(ctx);
      case 'users': return UsersPage(ctx);
      case 'roles': case 'permissions': return RolesPage(ctx);
      case 'security': return SecurityPage(ctx);
      case 'settings': return SettingsPage(ctx);
      case 'overrides': return OverridesPage(ctx);
      case 'apps': return AppsPage(ctx);
      case 'models': return ModelsPage(ctx);
      case 'naming': return NamingPage(ctx);
      case 'periods': return PeriodsPage(ctx);
      case 'prints': return PrintsPage(ctx);
      case 'currencies': return CurrenciesPage(ctx);
      case 'routing': return RoutingPage(ctx);
      case 'sites': return SitesPage(ctx);
      case 'proxy': return ProxyPage(ctx);
      case 'jobs': return JobsPage(ctx);
      case 'backups': return BackupsPage(ctx);
      case 'eva': return EvaSettingsPage(ctx);
      case 'mcp': return McpPage(ctx);
      case 'usage': return UsagePage(ctx);
      case 'connectors': return ConnectorsPage(ctx);
      case 'email': return EmailPage(ctx);
      case 'keys': return ApiKeysPage(ctx);
      case 'audit': return AuditPage(ctx);
      case 'log': return ToolLogPage(ctx);
      case 'system': return SystemPage(ctx);
      default: return Overview(ctx);
    }
  };
  // The page is built once per route; Permissions renders the same page as Roles & permissions.
  const shown = derive(() => route.get() === 'permissions' ? 'roles' : route.get());
  view.append(html`<div class="ctl-page">${match(shown, {}, page)}</div>` as Node);
  mountToasts();
  return html`<div class="ctl-shell" class:nav-open=${open}>
    <a class="ctl-skip" href="#ctl-main" on:click=${(event: Event) => { event.preventDefault(); view.focus(); }}>Skip to the page</a>
    ${SystemStrip(ctx, open, back)}${rail}<div class="ctl-navscrim" on:click=${() => open.set(false)}></div>${view}${ChangeBar(ctx)}</div>` as HTMLElement;
}

/** The graphite strip: which instance this is, where it runs, its ids and version, what needs attention, and the
 * way out. Ids are in the Controls state only, which signed-out visitors and sub-hosts never get. */
function SystemStrip(ctx: ControlsContext, open: Cell<boolean>, back: HTMLElement): HTMLElement {
  const s = () => ctx.state.get();
  const idChip = (label: string, value: string) => html`<span class="ctl-idchip ctl-hide-md"><em>${label}</em>${value}
    <button type="button" class="cp" aria-label=${`Copy the ${label} id`} on:click=${() => void copyText(value, `the ${label} id`)}>${Icon('copy', { size: 'xs' })}</button></span>`;
  const scheme = cell(resolveTheme(currentTheme()));
  const toggleTheme = async () => {
    const before = currentTheme(), next = scheme.peek() === 'dark' ? 'light' : 'dark';
    applyTheme(next);
    scheme.set(next);
    try { await ctx.api.request('PATCH', '/api/_settings/me/prefs', { body: { theme: next } }); }
    catch { applyTheme(before); scheme.set(resolveTheme(before)); toast('The theme could not be saved', { tone: 'error' }); }
  };
  const attention = () => s().attention.length;
  return html`<header class="ctl-strip">
    <button type="button" class="ctl-sbtn ctl-menu" aria-label="Sections" aria-controls="ctl-rail" aria-expanded=${() => String(open.get())}
      on:click=${() => open.set(!open.peek())}>${Icon('menu', { size: 'sm' })}</button>
    <span class="ctl-mark"><span class="mk">${Icon('settings')}</span><b>evlet</b><small>Controls</small></span>
    <span class="ctl-vr ctl-hide-sm"></span>
    <span class="ctl-inst"><b>${() => s().instance.name}</b><span>${() => s().instance.host}</span></span>
    ${() => s().instance.mode ? html`<span class=${`ctl-mode ${s().instance.mode === 'production' ? 'prod' : 'dev'}`}
      title=${`This project is in ${s().instance.mode} mode (project.json)`}>${s().instance.mode === 'production' ? 'Production' : 'Development'}</span>` : null}
    ${() => s().instance.id ? idChip('instance', s().instance.id!) : null}
    ${() => s().instance.project ? idChip('project', s().instance.project!) : null}
    <span class="ctl-ver ctl-hide-md">${() => `${s().instance.evlet ? `v${s().instance.evlet}` : 'dev'} · cfg ${s().instance.version}`}</span>
    <span class="grow"></span>
    <a class="ctl-health" href=${ctx.router.href('attention', {})} aria-label=${() => attention() ? `Needs attention: ${attention()}` : 'Nothing needs attention'}>
      <span class=${() => attention() ? 'ctl-dot warn' : 'ctl-dot ok'}></span><span class="ctl-hide-sm">${() => attention() ? 'Needs attention' : 'All clear'}</span>
      ${() => attention() ? html`<span class="n">${attention()}</span>` : null}</a>
    <button type="button" class="ctl-kbtn" aria-label="Jump to a section" aria-keyshortcuts="Control+K Meta+K" on:click=${() => openJump(ctx)}>
      ${Icon('search', { size: 'sm' })}<span>Jump to…</span><kbd>${formatKeys('Mod+K')}</kbd></button>
    <button type="button" class="ctl-sbtn" aria-label=${() => scheme.get() === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
      on:click=${() => void toggleTheme()}>${() => Icon(scheme.get() === 'dark' ? 'sun' : 'moon', { size: 'sm' })}</button>
    ${back}
  </header>` as HTMLElement;
}

/** The jump list (Ctrl or Cmd K): every section and tab of Controls on Evlet's palette, filtered as you type. */
export function openJump(ctx: ControlsContext) {
  if (document.querySelector('.modal.palette')) return;
  const entries = ITEMS.flatMap(entry => (entry.tabs ?? [[entry.id, entry.label] as [ControlsRoute, string]]).map(([id, label]) =>
    ({ id, label: entry.tabs ? `${entry.label}: ${label}` : label, icon: entry.icon, group: entry.group || 'Controls' })));
  openModal({ title: 'Jump to', className: 'palette', body: close => {
    const query = cell(''), selected = cell(0);
    const found = derive(() => {
      const words = query.get().trim().toLowerCase().split(/\s+/).filter(Boolean);
      return entries.filter(entry => words.every(word => `${entry.label} ${entry.group}`.toLowerCase().includes(word)));
    });
    const go = (index: number) => { const entry = found.peek()[index]; if (!entry) return; close(); void ctx.router.go(entry.id, {}); };
    const keydown = (event: KeyboardEvent) => {
      const count = found.peek().length;
      if (event.key === 'ArrowDown') { event.preventDefault(); selected.set(count ? (selected.peek() + 1) % count : 0); }
      else if (event.key === 'ArrowUp') { event.preventDefault(); selected.set(count ? (selected.peek() - 1 + count) % count : 0); }
      else if (event.key === 'Enter') { event.preventDefault(); go(selected.peek()); }
      else if (keyMatches(event, 'Mod+K')) { event.preventDefault(); event.stopPropagation(); close(); }
    };
    return html`<div class="pal-in">${Icon('search', { size: 'lg' })}<input placeholder="Jump to a section" autocomplete="off" spellcheck="false" aria-label="Jump to"
        role="combobox" aria-expanded="true" aria-controls="ctl-jump-list" aria-activedescendant=${() => found.get().length ? `ctl-jump-${selected.get()}` : null}
        prop:value=${query} on:input=${(event: Event) => { query.set((event.target as HTMLInputElement).value); selected.set(0); }} on:keydown=${keydown}><kbd>Esc</kbd></div>
      <div class="pal-list" id="ctl-jump-list" role="listbox" aria-label="Sections">${() => found.get().length ? found.get().map((entry, index) => html`<div
        class="pal-it" class:on=${() => selected.get() === index} role="option" id=${`ctl-jump-${index}`} aria-selected=${() => String(selected.get() === index)}
        on:click=${() => go(index)} on:mousemove=${() => selected.set(index)}><span class="ic">${Icon(entry.icon, { size: 'sm' })}</span>
        <span class="lbl">${entry.label}</span><span class="grp">${entry.group}</span></div>`)
        : html`<div class="pal-empty"><div>No section matches</div><span>Try users, hosts, backups or keys.</span></div>`}</div>
      <div class="pal-foot"><span><kbd>↑</kbd><kbd>↓</kbd> Move</span><span><kbd>↵</kbd> Open</span><span><kbd>Esc</kbd> Close</span></div>`;
  } });
}

export function ChangeBar(ctx: ControlsContext): Node {
  const count = derive(() => ctx.drafts.changes.get().length);
  return when(count, () => html`<div class="ctl-changebar" role="region" aria-label="Unsaved changes"><span class="ctl-dot"></span>
    <strong role="status">${() => `${plural(count.get(), 'unsaved change')}`}</strong><span class="m">Saved to this instance as overrides. App files stay as they are.</span>
    <span class="grow"></span>
    ${Button({ label: 'Review', icon: 'list-checks', onClick: () => openReview(ctx) })}
    ${Button({ label: 'Discard', onClick: () => { ctx.drafts.discard(); toast('Changes discarded'); } })}
    ${Button({ label: () => ctx.drafts.saving.get() ? 'Saving…' : 'Save changes', icon: 'check', variant: 'primary', disabled: ctx.drafts.saving,
      tip: `Save (${formatKeys('Mod+S')})`, onClick: () => void ctx.saveDrafts() })}</div>`);
}

/** An icon button that copies a value (an id, a host, a command). */
export const copyButton = (value: string, what: string) => html`<button type="button" class="icon-btn" aria-label=${`Copy ${what}`}
  on:click=${() => void copyText(value, what)}>${Icon('copy', { size: 'sm' })}</button>`;

/** Before and after of one change, as a diff: what is saved now struck through, what will be saved inserted. */
export const Diff = (from: Child, to: Child) => html`<span class="ctl-diff"><del class="ctl-from">${from}</del><span aria-hidden="true">→</span><ins class="ctl-to">${to}</ins></span>`;

export function openReview(ctx: ControlsContext) {
  const rows = ctx.drafts.changes.peek();
  if (!rows.length) return;
  openModal({ title: `${plural(rows.length, 'unsaved change')}`, icon: 'list-checks', tint: 'teal', narrow: true, className: 'ctl-review',
    onSubmit: () => void ctx.saveDrafts(),
    body: () => html`<div class="table-wrap"><table class="dt ctl-table"><thead><tr><th>Area</th><th>What</th><th>Change</th></tr></thead><tbody>
      ${rows.map(change => {
        const text = describe(change, ctx.state.peek().scopes);
        const error = () => ctx.drafts.errors.get().get(change.id);
        return html`<tr><td>${StatusPill({ label: text.area, tint: 'slate' })}</td><td class="mono wrap">${text.target}</td>
          <td class="wrap">${Diff(text.from, text.to)}${when(error, () => html`<div class="ctl-err">${error}</div>`)}</td></tr>`;
      })}</tbody></table></div>
      <p class="muted ctl-small">Saved changes apply to new requests straight away. People who are signed in pick them up on their next page load.</p>`,
    footer: close => html`${Button({ label: 'Discard all', onClick: () => { ctx.drafts.discard(); close(); toast('Changes discarded'); } })}<span class="grow"></span>
      ${DialogFooter({ cancel: close, submit: { label: 'Save changes', onClick: async () => { await ctx.saveDrafts(); if (!ctx.drafts.changes.peek().length) close(); } } })}`,
  });
}

// ---------- overview and needs attention ----------

const TONES: Record<string, 'amber' | 'rose' | 'blue'> = { red: 'rose', rose: 'rose', amber: 'amber', blue: 'blue' };

/** One Needs attention item: what is wrong, the line to copy if any, and the section that fixes it. */
export function AttentionRow(ctx: ControlsContext, entry: Attention): HTMLElement {
  const where = navItem(entry.page);
  const tint = TONES[entry.tone] ?? 'amber';
  return html`<a class="ctl-att" href=${ctx.router.href((ALIASES[entry.page as ControlsRoute] ?? (entry.page in ROUTES ? entry.page : where.id)) as ControlsRoute, {})}>
    <span class=${`sev b-${tint}`}>${Icon(entry.icon, { size: 'sm' })}</span>
    <span class="t"><b>${entry.title}</b><span>${entry.text}</span>${entry.line ? html`<code class="ctl-attn-line">${entry.line}</code>` : null}</span>
    <span class="where">${where.label}${Icon('chevron-right', { size: 'xs' })}</span></a>` as HTMLElement;
}

function Overview(ctx: ControlsContext): HTMLElement {
  const s = () => ctx.state.get();
  const stat = (label: string, icon: string, value: () => Child, note: () => string, page: ControlsRoute) =>
    html`<a class="ctl-stat" href=${ctx.router.href(page, {})}><span class="l">${Icon(icon, { size: 'sm' })}${label}</span>
      <span class="v">${value}<small>${note}</small></span></a>`;
  const updates = () => s().apps.filter(app => app.update || app.restart).length;
  const health = (dot: () => string, label: string, value: () => Child) => html`<dt><span class=${() => `ctl-dot ${dot()}`}></span>${label}</dt><dd>${value}</dd><dd></dd>`;
  return html`<div>
    ${Head(s().instance.name, 'The control panel of this instance: who can sign in, what they can do, where it is served and how it is running. What you change here is saved to this instance only.',
      [Button({ label: 'Jump to…', icon: 'search', onClick: () => openJump(ctx) }), Button({ label: 'Users', icon: 'users', variant: 'primary', onClick: () => void ctx.router.go('users', {}) })])}
    <div class="ctl-stats">
      ${stat('Active users', 'users', () => s().users.active, () => `of ${s().users.total}`, 'users')}
      ${stat('Needs attention', 'triangle-alert', () => s().attention.length, () => s().attention.length ? 'to look at' : 'all clear', 'attention')}
      ${stat('Installed apps', 'package', () => s().apps.length, () => updates() ? `${updates()} waiting` : plural(s().models.length, 'model'), 'apps')}
      ${stat('Overrides', 'file-text', () => s().overrides, () => 'changed from app files', 'overrides')}
    </div>
    <div class="ctl-cols">
      <div class="ctl-stack">
        <section class="ctl-card"><div class="ctl-card-head"><div><h2>Needs attention ${() => s().attention.length ? html`<span class="chip b-amber">${s().attention.length}</span>` : null}</h2></div>
          <a class="ctl-link" href=${ctx.router.href('attention', {})}>All ${Icon('arrow-right', { size: 'xs' })}</a></div>
          ${() => s().attention.length ? s().attention.slice(0, 5).map(entry => AttentionRow(ctx, entry)) : html`<div class="ctl-empty">Everything is working.</div>`}
        </section>
        <section class="ctl-card"><div class="ctl-card-head"><div><h2>Recent changes</h2><p>Every change made in Controls is logged</p></div>
          <a class="ctl-link" href=${ctx.router.href('audit', {})}>Audit log ${Icon('arrow-right', { size: 'xs' })}</a></div>
          ${() => s().audit.length ? AuditRows(s().audit) : html`<div class="ctl-empty">No changes yet.</div>`}
        </section>
      </div>
      <div class="ctl-stack">
        <section class="ctl-card"><div class="ctl-card-head"><div><h2>Health</h2></div></div>
          <dl class="ctl-props ctl-health-list">
            ${health(() => updates() ? 'warn' : 'ok', 'Apps', () => updates() ? `${plural(updates(), 'app')} waiting` : 'Up to date')}
            ${health(() => s().jobs.failed ? 'err' : 'ok', 'Jobs', () => s().jobs.failed ? `${plural(s().jobs.failed, 'failed job')}` : 'No failures')}
            ${health(() => s().attention.some(entry => ['connectors', 'email'].includes(entry.page)) ? 'err' : 'ok', 'Connectors',
              () => s().attention.some(entry => ['connectors', 'email'].includes(entry.page)) ? 'A test failed' : 'No failed tests')}
            ${health(() => s().two_step ? 'ok' : 'warn', 'Two-step sign-in', () => s().two_step ? 'Available' : 'Not available')}
          </dl></section>
        <section class="ctl-card"><div class="ctl-card-head"><div><h2>Instance</h2></div>
          <a class="ctl-link" href=${ctx.router.href('system', {})}>System ${Icon('arrow-right', { size: 'xs' })}</a></div>
          <dl class="ctl-props"><dt>Name</dt><dd>${() => s().instance.name}</dd><dd></dd>
            <dt>Primary host</dt><dd class="mono">${() => s().instance.host}</dd><dd class="act">${() => copyButton(s().instance.host, 'the host')}</dd>
            ${() => s().instance.id ? html`<dt>Instance id</dt><dd class="mono">${s().instance.id}</dd><dd class="act">${copyButton(s().instance.id!, 'the instance id')}</dd>` : null}
            ${() => s().instance.project ? html`<dt>Project id</dt><dd class="mono">${s().instance.project}</dd><dd class="act">${copyButton(s().instance.project!, 'the project id')}</dd>` : null}
            ${() => s().instance.mode ? html`<dt>Mode</dt><dd>${StatusPill({ label: s().instance.mode!, tint: s().instance.mode === 'production' ? 'rose' : 'amber' })}</dd><dd></dd>` : null}
            <dt>Evlet</dt><dd class="mono">${() => s().instance.evlet || 'Development'}</dd><dd></dd>
            <dt>Config version</dt><dd class="mono num">${() => s().instance.version}</dd><dd></dd></dl></section>
      </div>
    </div></div>` as HTMLElement;
}

function AttentionPage(ctx: ControlsContext): HTMLElement {
  const s = () => ctx.state.get();
  return html`<div>
    ${Head('Needs attention', 'What is wrong on this instance now, and where to fix it. An item leaves the list once it is fixed.',
      Button({ label: 'Check again', icon: 'rotate-ccw', onClick: async () => { try { await ctx.reload(); toast('Checked again'); } catch { toast('Could not check again', { tone: 'error' }); } } }))}
    <section class="ctl-card">${() => s().attention.length ? s().attention.map(entry => AttentionRow(ctx, entry))
      : html`<div class="ctl-empty">${Icon('circle-check', { size: 'sm' })} Nothing needs attention. Everything is working.</div>`}</section>
  </div>` as HTMLElement;
}

