// Settings: every instance setting Controls can change, in one list, with what the app files set and what this
// instance uses. A reset goes through the change bar like any override; each setting is edited on its own section,
// which the row links to. And API keys, on the shared keys table.

import { html } from '../dom';
import { cell, derive } from '../reactive';
import { Button, Icon, SearchInput } from '../ui/base';
import { Diff, Head, type ControlsContext, type ControlsRoute } from './app';
import { idOf, SETTING_LABELS, settingText } from './drafts';
import type { OverrideItem } from './client';
import { KeysPage } from './keys';

/** The section that edits a setting, by its key's prefix. */
const HOME: Array<[RegExp, ControlsRoute, string]> = [
  [/^security\./, 'security', 'Sign-in & security'], [/^mcp\./, 'mcp', 'MCP'], [/^eva\./, 'eva', 'Eva'], [/^mail\./, 'email', 'Email'],
  [/^display\.currencies$/, 'currencies', 'Currencies'], [/^unsaved\./, 'jobs', 'Jobs'], [/^schedule\./, 'jobs', 'Jobs'],
];
/** A setting's name: its label, else its key's last part in words. */
const labelOf = (key: string) => SETTING_LABELS[key] ?? (key.split('.').pop() ?? key).replace(/_/g, ' ').replace(/^./, letter => letter.toUpperCase());
const homeOf = (key: string): [ControlsRoute, string] => {
  const found = HOME.find(([pattern]) => pattern.test(key));
  return found ? [found[1], found[2]] : ['overrides', 'Overrides'];
};
const GROUPS: Record<string, string> = { security: 'Sign-in & security', mcp: 'MCP', eva: 'Eva', mail: 'Email', display: 'Display', unsaved: 'Unsaved changes', schedule: 'Schedules' };

export function SettingsPage(ctx: ControlsContext): HTMLElement {
  const { drafts } = ctx;
  const query = cell('');
  const rows = derive(() => [...drafts.saved.get().values()].filter(item => item.kind === 'setting')
    .filter(item => { const text = query.get().trim().toLowerCase(); return !text || `${item.key} ${SETTING_LABELS[item.key] ?? ''}`.toLowerCase().includes(text); })
    .sort((a, b) => a.key.localeCompare(b.key)));
  const groups = derive(() => {
    const result = new Map<string, OverrideItem[]>();
    for (const item of rows.get()) {
      const group = GROUPS[item.key.split('.')[0]] ?? 'Other';
      result.set(group, [...(result.get(group) ?? []), item]);
    }
    return [...result];
  });
  const row = (item: OverrideItem) => {
    const id = idOf('setting', item.key);
    const [route, where] = homeOf(item.key);
    const value = () => drafts.value(id);
    const source = () => drafts.dirty(id) ? ['dirty', 'Draft'] : drafts.overridden(id) ? ['ov', 'Override'] : item.source === 'app' ? ['app', 'App'] : ['def', 'Default'];
    return html`<div class="ctl-set" class:dirty=${() => drafts.dirty(id)}>
      <div class="n"><b>${labelOf(item.key)}${() => html`<span class=${`ctl-tag ${source()[0]}`}>${source()[1]}</span>`}</b><code>${item.key}</code>
        ${() => drafts.errors.get().has(id) ? html`<span class="ctl-err">${drafts.errors.get().get(id)}</span>` : null}</div>
      <div class="v">${() => drafts.overridden(id) || drafts.dirty(id)
        ? Diff(settingText(item.key, item.file), settingText(item.key, value()))
        : html`<span class="mono">${settingText(item.key, value())}</span>`}
        ${() => drafts.overridden(id) ? Button({ icon: 'rotate-ccw', size: 'small', variant: 'ghost', tip: 'Reset to the file value', onClick: () => drafts.reset(id) }) : null}
        <a class="ctl-link" href=${ctx.router.href(route, {})} aria-label=${`Change ${labelOf(item.key)} in ${where}`}>${where}${Icon('arrow-right', { size: 'xs' })}</a></div></div>`;
  };
  return html`<div>
    ${Head('Settings', 'Every setting this instance can change, with the value from the app files and the one in use. Each is changed in its own section; a reset waits in the change bar until you save.')}
    <div class="toolbar">${SearchInput({ value: query, placeholder: 'Filter settings', label: 'Filter settings' })}<span class="grow"></span>
      <span class="muted ctl-small">${() => `${rows.get().filter(item => drafts.overridden(idOf('setting', item.key))).length} of ${rows.get().length} changed here`}</span></div>
    <div class="ctl-stack">${() => groups.get().length ? groups.get().map(([group, items]) => html`<section class="ctl-card">
      <div class="ctl-card-head"><div><h2>${group}</h2></div></div>${items.map(row)}</section>`)
      : html`<section class="ctl-card"><div class="ctl-empty">No settings match.</div></section>`}</div>
  </div>` as HTMLElement;
}

export function ApiKeysPage(ctx: ControlsContext): HTMLElement {
  const users = async (query: string, offset: number) => {
    const page = await ctx.api.users(offset, { q: query, active: true });
    return { ...page, items: page.items.filter(item => item.active && (ctx.state.peek().me.role === 'admin' || item.role !== 'admin')) };
  };
  return KeysPage({ api: ctx.api, users, models: () => ctx.state.get().models.map(item => ({ name: item.name, label: item.label })),
    title: 'API keys', sub: "Keys let scripts and other systems call the API as a user. Each key has that user's permissions, narrowed to its scope.",
    empty: 'No keys yet.', head: Head });
}

