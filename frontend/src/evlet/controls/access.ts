// Roles & permissions and Sign-in & security: overrides. Each change is a draft until Save; an override can only make
// a rule stricter than the app files, and the server checks every rule again.

import { html, when, type Child } from '../dom';
import { cell, derive } from '../reactive';
import { Button, Checkbox, Icon, IconButton, SearchInput, Switch } from '../ui/base';
import { openDrawer, toast } from '../ui/layers';
import { Dropdown } from '../ui/pickers';
import { Callout, Head, type ControlsContext } from './app';
import { OPS, type ModelInfo, type PermValue } from './client';
import { idOf, SETTING_LABELS } from './drafts';
import { settingKit } from '../ui/settings-helpers';
import { isAdmin, newRole, removeRole, RoleChip, setRoleFlag } from './people';

const ORDER = ['read', 'create', 'update', 'delete', 'activity', 'print', 'void', 'revise', 'unpost', 'repost'];
const cap = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

/** Keep a rule consistent the way the server expects it: write needs read, no access clears fields and rows. */
export function normalize(value: PermValue, file: PermValue): PermValue {
  let ops = ORDER.filter(op => value.ops.includes(op));
  if (ops.length && !ops.includes('read')) ops = ['read', ...ops];
  if (!ops.includes('create')) ops = ops.filter(op => op !== 'revise');
  if (!ops.includes('update')) ops = ops.filter(op => op !== 'repost');
  if (!ops.length) return { ops: [], read: null, write: null, scope: null };
  return { ops, read: value.read, write: ops.some(op => op !== 'read') ? value.write : null, scope: file.scope ?? value.scope };
}

export function toggleOp(value: PermValue, file: PermValue, op: string): PermValue {
  let ops = new Set(value.ops);
  if (ops.has(op)) { ops.delete(op); if (op === 'read') ops = new Set(); }
  else { ops.add(op); ops.add('read'); }
  return normalize({ ...value, ops: [...ops], read: ops.size ? value.read : null }, file);
}

/** Where a rule comes from now: a draft not saved yet, an override saved here, the app files or the framework default. */
const SOURCE: Record<string, [string, string]> = { draft: ['dirty', 'Draft'], ov: ['ov', 'Override'], app: ['app', 'App'], framework: ['def', 'Default'] };
const Source = (kind: string) => html`<span class=${`ctl-tag ${SOURCE[kind][0]}`}>${SOURCE[kind][1]}</span>`;
/** The operations beyond read, create, update and delete that a model offers (print, void, revise ...): the Actions column. */
const ACTIONS = ORDER.filter(op => !(OPS as readonly string[]).includes(op));
const TINT: Record<string, string> = { admin: 'violet', portal: 'amber' };

function fieldSummary(model: ModelInfo, value: PermValue) {
  if (!value.ops.length) return '—';
  const all = model.fields.length, read = value.read ? value.read.length : all, write = value.write ? value.write.length : all;
  const writes = value.ops.some(op => op !== 'read');
  if (read === all && (!writes || write === all)) return 'All fields';
  return writes ? `${read} read · ${write} write` : `${read} of ${all}`;
}

/** Arrow keys move between the matrix's checkboxes, like a grid: left and right along a model, up and down along a column. */
function gridKeys(event: KeyboardEvent) {
  const moves: Record<string, [number, number]> = { ArrowLeft: [0, -1], ArrowRight: [0, 1], ArrowUp: [-1, 0], ArrowDown: [1, 0] };
  const move = moves[event.key];
  const cell = (event.target as HTMLElement).closest('td.c');
  if (!move || !cell) return;
  const table = cell.closest('table')!;
  const rows = [...table.querySelectorAll('tbody tr')].filter(row => row.querySelector('td.c'));
  let row = rows.indexOf(cell.parentElement as HTMLTableRowElement), column = [...cell.parentElement!.querySelectorAll('td.c')].indexOf(cell);
  for (;;) {
    row += move[0]; column += move[1];
    // A box the app files do not allow can't take focus: skip it.
    const target = rows[row]?.querySelectorAll('td.c')[column]?.querySelector<HTMLElement>('[role="checkbox"]:not(:disabled)');
    if (!rows[row] || column < 0 || column >= rows[row].querySelectorAll('td.c').length) return;
    if (target) { event.preventDefault(); target.focus(); return; }
  }
}

// ---------- roles & permissions ----------

/**
 * Roles & permissions: one tab per role, its flags, and the permissions matrix of every model. The matrix is a
 * Controls component (Evlet has no grid of checkboxes with per-cell drafts and the "write needs read" coupling):
 * built from .dt and .check. Greyed boxes are not allowed by the app files; a change here is a draft until Save.
 */
export function RolesPage(ctx: ControlsContext): HTMLElement {
  const { drafts, state } = ctx;
  const roles = () => state.get().roles;
  const asked = ctx.router.route.peek()?.query.role;
  const role = cell(roles().some(item => item.id === asked) ? asked! : roles().find(item => item.id !== 'admin')?.id ?? 'admin', { name: 'permissions.role' });
  const query = cell('');
  const pick = (id: string) => { role.set(id); void ctx.router.go('roles', {}, { role: id }, { replace: true }); };
  const groups = derive(() => {
    const models = state.get().models.filter(model => !query.get() || model.name.toLowerCase().includes(query.get().toLowerCase()));
    const apps = [...new Set(models.map(model => model.app ?? ''))];
    return apps.map(app => [app, models.filter(model => (model.app ?? '') === app)] as const);
  });
  const current = () => roles().find(item => item.id === role.get());
  const locked = () => role.get() === 'admin';
  const dirtyRole = (id: string) => drafts.changes.get().some(change => change.item.kind === 'perm' && change.item.key.startsWith(`${id}|`));

  const row = (model: ModelInfo) => {
    const id = idOf('perm', `${role.peek()}|${model.name}`);
    const item = () => drafts.saved.get().get(id);
    const value = () => drafts.value<PermValue>(id);
    const saved = () => (item()!.value ?? item()!.file) as PermValue;
    const file = () => item()!.file as PermValue;
    const source = () => drafts.dirty(id) ? 'draft' : drafts.overridden(id) ? 'ov' : item()?.source ?? 'framework';
    if (!drafts.saved.peek().has(id)) return null;
    const actions = () => ACTIONS.filter(op => file().ops.includes(op));
    const has = (ops: string[], value: PermValue) => ops.every(op => value.ops.includes(op));
    const toggleActions = () => {
      let next = value();
      const on = has(actions(), next);
      for (const op of actions()) if (next.ops.includes(op) === on) next = toggleOp(next, file(), op);
      drafts.set(id, next);
    };
    const cellDirty = (ops: string[]) => () => ops.length > 0 && drafts.dirty(id) && has(ops, value()) !== has(ops, saved());
    const disabled = () => locked() || !value().ops.length;
    return html`<tr class:ctl-ovrow=${() => drafts.overridden(id)}>
      <td><span class="mname">${model.name}</span>${when(() => drafts.dirty(id), () => html` <span class="ctl-tag dirty">Unsaved</span>`)}
        ${actions().length ? html`<span class="acts">${actions().join(' · ')}</span>` : null}
        ${when(() => drafts.errors.get().has(id), () => html`<span class="ctl-err">${() => drafts.errors.get().get(id)}</span>`)}</td>
      ${OPS.map(op => html`<td class="c" class:dirty=${cellDirty([op])}>${Checkbox({ checked: () => value().ops.includes(op), ariaLabel: `${cap(op)} ${model.name}`,
        disabled: () => locked() || !file().ops.includes(op), onChange: () => drafts.set(id, toggleOp(value(), file(), op)) })}</td>`)}
      <td class="c" class:dirty=${() => cellDirty(actions())()}>${Checkbox({ checked: () => actions().length > 0 && has(actions(), value()),
        mixed: () => !has(actions(), value()) && actions().some(op => value().ops.includes(op)),
        ariaLabel: `Actions on ${model.name}`, disabled: () => locked() || !actions().length, onChange: toggleActions })}</td>
      <td><button type="button" class="rule" class:on=${() => Boolean(value().ops.length && value().scope)} disabled=${disabled}
        aria-label=${() => `Rows of ${model.name}: ${value().ops.length ? state.get().scopes[value().scope ?? ''] ?? value().scope : 'none'}`}
        on:click=${() => openRule(ctx, role.peek(), model)}>${Icon('filter', { size: 'xs' })}${() => value().ops.length ? state.get().scopes[value().scope ?? ''] ?? value().scope : '—'}</button></td>
      <td><button type="button" class="rule" class:on=${() => fieldSummary(model, value()) !== 'All fields' && value().ops.length > 0} disabled=${disabled}
        aria-label=${() => `Fields of ${model.name}: ${fieldSummary(model, value())}`}
        on:click=${() => openRule(ctx, role.peek(), model)}>${Icon('columns-3', { size: 'xs' })}${() => fieldSummary(model, value())}</button></td>
      <td>${() => Source(source())}</td>
      <td class="r">${() => drafts.overridden(id) && !locked() ? IconButton({ icon: 'rotate-ccw', tip: item()?.source === 'app' ? 'Reset to app rule' : 'Reset to framework default', size: 'small', onClick: () => drafts.reset(id) }) : null}</td></tr>`;
  };

  const flag = (key: 'opens_controls' | 'manage_sites' | 'customize_workspaces', label: string) => html`<span class="ctl-flag">${() => {
    const row = current()!;
    const on = key === 'opens_controls' ? row.opens_controls : Boolean(row[key]);
    return Switch({ on, label, disabled: row.id === 'admin' || row.realm !== 'desk' || !isAdmin(ctx), ariaLabel: `${label} for ${row.id}`,
      onChange: next => void setRoleFlag(ctx, row, key, next) });
  }}${() => current()!.id === 'admin' ? html`<span class="muted">Always</span>` : current()!.realm !== 'desk' ? html`<span class="muted">Desk roles only</span>` : null}</span>`;

  return html`<div>
    ${Head('Roles & permissions', 'What each role can do, model by model. App files set the most a role can have (greyed boxes are not allowed there); a change here is an override that can only narrow or restore it. The server checks every rule again.',
      isAdmin(ctx) ? Button({ label: 'New role', icon: 'plus', onClick: () => newRole(ctx, pick) }) : null)}
    <div class="tabs pill-tabs ctl-roletabs" role="tablist" aria-label="Role">${() => roles().map(item => html`<button type="button" role="tab"
      class:on=${() => role.get() === item.id} aria-selected=${() => String(role.get() === item.id)} on:click=${() => pick(item.id)}>
      <span class=${`ctl-dot c-${TINT[item.id] ?? (item.kind === 'custom' ? 'teal' : 'slate')}`} style="background:currentColor" aria-hidden="true"></span>${item.id}<span class="n">${item.users}</span>
      ${() => dirtyRole(item.id) ? html`<span class="ctl-dot warn" title="Unsaved changes"></span>` : null}</button>`)}</div>
    <section class="ctl-card">
      ${() => { const row = current(); if (!row) return null; return html`<div class="ctl-rolehead"><strong class="mono">${row.id}</strong>
        <span class=${`ctl-tag ${row.kind === 'custom' ? 'ov' : 'def'}`}>${row.kind === 'custom' ? (row.app ? `from ${row.app}` : 'custom') : 'framework'}</span>
        <span class="muted ctl-small">${[row.base ? `based on ${row.base}` : '', `signs in on ${row.realm}`, row.description].filter(Boolean).join(' · ')}</span>
        <span class="grow"></span>
        ${SearchInput({ value: query, placeholder: 'Filter models', label: 'Filter models' })}
        ${row.kind === 'custom' && !row.declared && isAdmin(ctx) ? Button({ icon: 'trash-2', tip: `Delete ${row.id}`, size: 'small', variant: 'ghost',
          onClick: () => removeRole(ctx, row, () => pick(roles().find(item => item.id !== 'admin')?.id ?? 'admin')) }) : null}</div>`; }}
      <div class="ctl-flags">${flag('opens_controls', 'Opens Controls')}${flag('manage_sites', 'Manage sites')}${flag('customize_workspaces', 'Customize workspaces')}</div>
      ${when(locked, () => html`<div class="ctl-pad">${Callout('info', 'lock', 'Admin always has full access. This keeps at least one role able to fix the instance.')}</div>`)}
      <div class="table-wrap"><table class="dt ctl-table ctl-matrix" on:keydown=${gridKeys}><thead><tr><th>Model</th>${OPS.map(op => html`<th class="c">${cap(op)}</th>`)}<th class="c">Actions</th>
        <th>Rows</th><th>Fields</th><th>Source</th><th><span class="sr-only">Reset</span></th></tr></thead>
        <tbody>${() => { role.get(); return groups.get().length ? groups.get().map(([app, models]) => [
          html`<tr class="ctl-group"><td colspan="10">${app || 'Models'}</td></tr>`, models.map(row)])
          : html`<tr><td colspan="10"><div class="ctl-empty">No models match.</div></td></tr>`; }}</tbody></table></div>
      <div class="ctl-mlegend"><span><i></i>Unsaved change</span><span>${Source('app')} set by the app files</span><span>${Source('ov')} saved on this instance</span>
        <span>${Source('framework')} framework default</span><span>Greyed: not allowed by the app files</span>
        ${() => current()?.base ? html`<span>Inherits from ${RoleChip(current()!.base!)}</span>` : null}</div>
    </section>
    <p class="muted ctl-small ctl-after">Create, update and delete need read access. Turning off read turns them off too. A custom role starts from its base role's app rules; overrides on editor or viewer do not carry over to it. Opening Controls is a separate right from any model permission; only admins change it, and <code>evlet controls grant &lt;instance&gt; &lt;user&gt;</code> restores access from the server shell.</p>
  </div>` as HTMLElement;
}

function openRule(ctx: ControlsContext, role: string, model: ModelInfo) {
  const { drafts, state } = ctx;
  const id = idOf('perm', `${role}|${model.name}`);
  const value = () => drafts.value<PermValue>(id);
  const file = drafts.saved.peek().get(id)!.file as PermValue;
  const names = model.fields.map(item => item.name);
  const fileRead = new Set(file.read ?? names);
  const fileWrite = new Set((file.write ?? names).filter(name => fileRead.has(name)));
  const writes = () => value().ops.some(op => op !== 'read');
  const reads = (name: string) => !value().read || value().read!.includes(name);
  const writesField = (name: string) => writes() && reads(name) && (!value().write || value().write!.includes(name));
  const ordered = (list: string[]) => list.length === names.length ? null : names.filter(name => list.includes(name));
  const toggleField = (name: string, kind: 'read' | 'write') => {
    let read = value().read ?? [...names], write = value().write ?? [...names];
    if (kind === 'read') {
      if (read.includes(name)) { read = read.filter(item => item !== name); write = write.filter(item => item !== name); }
      else read = [...read, name];
    } else write = write.includes(name) ? write.filter(item => item !== name) : [...write, name];
    if (!read.length) { toast('Keep at least one readable field, or turn off read instead', { tone: 'info' }); return; }
    drafts.set(id, normalize({ ...value(), read: ordered(read), write: ordered(write.filter(item => read.includes(item))) }, file));
  };
  const scopes = file.scope ? [file.scope] : model.scopes;
  const scopeOption = (scope: string | null) => html`<label class="ctl-radio"><input type="radio" name="ctl-scope" checked=${() => value().scope === scope}
      disabled=${Boolean(file.scope)} on:change=${() => drafts.set(id, normalize({ ...value(), scope }, file))}>
      <span><strong>${state.peek().scopes[scope ?? ''] ?? scope}</strong>${scope ? html`<small class="mono">${scope}</small>` : null}
      ${scope === 'own_customer' ? html`<small>Records of the customers the user is linked to (evlet link-user).</small>` : null}</span></label>`;
  openDrawer({ title: `${model.name} for ${role}`, icon: 'list-checks', tint: 'blue', className: 'ctl-drawer',
    body: () => html`<div class="ctl-form">
      <section class="ctl-section"><h3>Can</h3><div class="ctl-chips">${OPS.map(op => html`<button type="button" class="ctl-chip" class:on=${() => value().ops.includes(op)}
        aria-pressed=${() => String(value().ops.includes(op))} disabled=${!file.ops.includes(op)}
        on:click=${() => drafts.set(id, toggleOp(value(), file, op))}>${() => value().ops.includes(op) ? Icon('check', { size: 'xs' }) : null}${cap(op)}</button>`)}</div></section>
      ${when(() => value().ops.length, () => html`<section class="ctl-section"><h3>Which records</h3>${scopes.map(scopeOption)}
        ${file.scope ? html`<p class="muted ctl-small">This filter comes from the app and can't be changed here.</p>` : null}</section>
      <section class="ctl-section"><div class="ctl-line"><h3 class="grow">Fields</h3>${Button({ label: 'All fields', size: 'small', variant: 'ghost',
        onClick: () => drafts.set(id, normalize({ ...value(), read: file.read, write: file.write }, file)) })}</div>
        <div class="table-wrap"><table class="dt ctl-table"><thead><tr><th>Field</th><th class="c">Read</th><th class="c">Write</th></tr></thead><tbody>
        ${model.fields.map(item => html`<tr><td><span class="mono">${item.name}</span><span class="ctl-sub">${item.label}</span></td>
          <td class="c">${Checkbox({ checked: () => reads(item.name), ariaLabel: `Read ${item.name}`, disabled: !fileRead.has(item.name), onChange: () => toggleField(item.name, 'read') })}</td>
          <td class="c">${item.read_only ? html`<span class="muted" title="Read only field">${Icon('lock', { size: 'xs' })}</span>`
            : Checkbox({ checked: () => writesField(item.name), ariaLabel: `Write ${item.name}`, disabled: () => !writes() || !reads(item.name) || !fileWrite.has(item.name), onChange: () => toggleField(item.name, 'write') })}</td></tr>`)}
        </tbody></table></div></section>`)}
      <section class="ctl-section"><h3>${drafts.saved.peek().get(id)!.source === 'app' ? 'App rule' : 'Framework default'}</h3>
        <p class="muted ctl-small">${describeFile(file, state.peek().scopes, model)}</p></section></div>`,
    footer: close => html`${() => drafts.overridden(id) ? Button({ label: 'Reset', icon: 'rotate-ccw', onClick: () => drafts.reset(id) }) : null}<span class="grow"></span>
      ${Button({ label: 'Done', variant: 'primary', onClick: close })}`,
  });
}

function describeFile(file: PermValue, scopes: Record<string, string>, model: ModelInfo) {
  if (!file.ops.length) return 'No access.';
  const fields = file.read ? `${file.read.length} of ${model.fields.length} fields` : 'all fields';
  return `${file.ops.map(cap).join(', ')}, ${fields}, ${(scopes[file.scope ?? ''] ?? file.scope ?? '').toLowerCase()}.`;
}

// ---------- security ----------

export function SecurityPage(ctx: ControlsContext): HTMLElement {
  const { drafts, state } = ctx;
  const id = (key: string) => idOf('setting', key);
  const get = <T>(key: string) => drafts.value<T>(id(key));
  const file = <T>(key: string) => drafts.saved.peek().get(id(key))!.file as T;
  const desk = () => state.get().roles.filter(role => role.realm === 'desk');
  const { row, mark, error } = settingKit(drafts, id);
  // Only values up to the file's: Controls can make these stricter, never looser.
  const choose = (key: string, unit: string, options: number[]) => Dropdown({ label: SETTING_LABELS[key], ariaLabel: SETTING_LABELS[key], className: 'ctl-select',
    value: () => String(get<number>(key)), onChange: value => { if (value !== null) drafts.set(id(key), Number(value)); },
    choices: () => [...new Set([...options, file<number>(key)])].filter(option => option <= file<number>(key)).sort((a, b) => a - b)
      .map(option => ({ value: String(option), label: `${option} ${unit}` })) });
  // Password minimum and two-step sign-in for everyone but admins: either direction, 1 to 64 characters.
  const minimum = (event: Event) => {
    const input = event.target as HTMLInputElement;
    let value = Number.parseInt(input.value, 10);
    if (Number.isNaN(value)) value = file<number>('security.password_min');
    if (value < 1) { value = 1; toast("Minimum password length can't go below 1", { tone: 'info' }); }
    if (value > 64) { value = 64; toast("Minimum password length can't go above 64", { tone: 'info' }); }
    input.value = String(value);
    drafts.set(id('security.password_min'), value);
  };
  const ipError = cell('');
  const networks = (event: Event) => {
    const lines = (event.target as HTMLTextAreaElement).value.split('\n').map(line => line.trim()).filter(Boolean);
    const bad = lines.find(line => !/^[0-9A-Fa-f:.]+(\/\d{1,3})?$/.test(line) || !/[.:]/.test(line));
    ipError.set(bad ? `${bad} isn't an IP address or range.` : '');
    if (!bad) drafts.set(id('security.controls_ips'), lines);
  };
  const toggleTwoStep = (role: string) => {
    const now = get<string[]>('security.two_step_roles');
    drafts.set(id('security.two_step_roles'), desk().map(item => item.id).filter(item => item !== 'admin' && (item === role ? !now.includes(role) : now.includes(item))));
  };
  const admin = () => state.get().admin_rules ?? { password_min: file<number>('security.password_min'), two_step: true, sign_in: false };
  const everyone = () => get<boolean>('security.two_step');
  const isAdmin = () => state.get().me.role === 'admin';
  // A role that opens Controls needs two-step while this is on. Only an admin can switch it off.
  const controlsRoles = () => get<boolean | undefined>('security.controls_two_step') ?? true;
  const lengthText = (value: number) => value <= 1 ? 'any password' : `at least ${value} characters`;
  return html`<div>
    ${Head('Sign-in & security', 'Sign-in rules for this instance. Rules for admins come from config.py. Here you set them for everyone else.')}
    <div class="ctl-stack">
      <section class="ctl-card ctl-admin-rules"><div class="ctl-card-head"><div><h2>Admins ${Icon('lock', { size: 'xs' })}</h2>
        <p>Set in config.py with Security(...). Change them there and restart.</p></div></div>
        <div class="ctl-setrow"><div class="grow"><strong>Password length</strong><p>${() => `Admins need ${lengthText(admin().password_min)}.`}</p></div>
          <div class="ctl-setctl"><span>${() => admin().password_min <= 1 ? 'Any' : `${admin().password_min} chars`}</span>${Icon('lock', { size: 'sm' })}</div></div>
        <div class="ctl-setrow"><div class="grow"><strong>Two-step sign-in</strong><p>${() => admin().two_step ? 'Admins, the Administrator too, must use an authenticator app.' : 'Admins choose for themselves.'}</p></div>
          <div class="ctl-setctl"><span>${() => admin().two_step ? 'Required' : 'Optional'}</span>${Icon('lock', { size: 'sm' })}</div></div>
      </section>
      <section class="ctl-card"><div class="ctl-card-head"><div><h2>Sign-in</h2></div></div>
        ${row('security.password_min', 'Minimum password length', () => `Everyone but admins needs ${lengthText(get<number>('security.password_min'))}. config.py starts at ${file<number>('security.password_min')}. Use 1 to allow any password.`,
          html`<span class="ctl-addon"><input class="input num" type="number" min="1" max="64" aria-label="Minimum password length"
            prop:value=${() => String(get<number>('security.password_min'))} on:change=${minimum}><span>chars</span></span>`)}
        ${row('security.session_hours', 'Session length', () => `People sign in again after this long. Default is ${file<number>('security.session_hours')} hours.`, choose('security.session_hours', 'hours', [1, 4, 8, 12]))}
        ${row('security.lockout', 'Failed sign-ins before lockout', 'Sign-in is blocked for 15 minutes after this many wrong passwords from one network.', choose('security.lockout', 'attempts', [3, 4, 5]))}
      </section>
      <section class="ctl-card"><div class="ctl-card-head"><div><h2>Two-step sign-in ${mark('security.two_step_roles')}</h2>
        <p>People who must set up an authenticator app before they can sign in. Admins follow config.py.</p></div></div>
        ${row('security.two_step', 'Everyone', () => `Everyone but admins must use two-step sign-in. config.py starts with it ${file<boolean>('security.two_step') ? 'on' : 'off'}.`,
          Switch({ on: everyone, ariaLabel: 'Two-step sign-in for everyone', onChange: next => drafts.set(id('security.two_step'), next) }))}
        ${row('security.controls_two_step', 'Roles that open Controls', () => isAdmin()
          ? 'Every role that opens Controls must use two-step sign-in. On by default.'
          : 'Every role that opens Controls must use two-step sign-in. Only an admin can change this.',
          Switch({ on: controlsRoles, ariaLabel: 'Two-step sign-in for roles that open Controls', disabled: () => !isAdmin(),
            onChange: next => drafts.set(id('security.controls_two_step'), next) }))}
        <div class="ctl-pad"><p class="muted ctl-small">${() => everyone() ? 'Every role below needs it.' : 'Or only these roles:'}</p>
          <div class="ctl-chips">${() => desk().map(role => {
          const locked = role.id === 'admin';
          const byControls = () => !locked && role.opens_controls && controlsRoles();
          const on = () => locked ? admin().two_step : everyone() || byControls() || get<string[]>('security.two_step_roles').includes(role.id);
          return html`<button type="button" class="ctl-chip" class:on=${on}
          aria-pressed=${() => String(on())} disabled=${() => locked || everyone() || byControls()}
          title=${() => locked ? 'Set in config.py (admin_two_step)' : byControls() ? 'Opens Controls, so two-step is required' : null}
          on:click=${() => toggleTwoStep(role.id)}>${() => on() ? Icon('check', { size: 'xs' }) : null}${role.id}${locked ? Icon('lock', { size: 'xs' }) : null}</button>`; })}</div>
          ${when(() => !state.get().two_step, () => Callout('warn', 'info', 'Two-step sign-in arrives with personal settings. Until then this list is saved, but nobody is asked for a code yet.'))}
          ${when(() => drafts.errors.get().has(id('security.two_step_roles')), () => html`<span class="ctl-err">${() => drafts.errors.get().get(id('security.two_step_roles'))}</span>`)}</div>
      </section>
      <section class="ctl-card"><div class="ctl-card-head"><div><h2>Controls access</h2><p>Where this page can be opened from</p></div></div>
        <div class="ctl-setrow"><div class="grow"><strong>Path</strong><p>Fixed by the framework. Apps and routes.py can't take it.</p></div><div class="ctl-setctl"><code>/controls</code>${Icon('lock', { size: 'sm' })}</div></div>
        <div class="ctl-setrow"><div class="grow"><strong>Host</strong><p>Only the primary host serves Controls. Any other host gets a 404.</p></div><div class="ctl-setctl"><span>${() => state.get().instance.host}</span>${Icon('lock', { size: 'sm' })}</div></div>
        <div class="ctl-setrow"><div class="grow"><strong>Who can open it</strong><p>Roles with "Opens Controls" turned on. Anyone else gets a 404.</p></div>
          <div class="ctl-setctl"><span class="ctl-chips">${() => state.get().roles.filter(role => role.opens_controls).map(role => RoleChip(role.id))}</span>
          <a class="ctl-link" href=${ctx.router.href('roles', {})}>Roles ${Icon('arrow-right', { size: 'xs' })}</a></div></div>
        ${row('security.controls_ips', 'Allowed networks', () => state.get().controls.allow_ips.length
          ? `routes.py already limits Controls to ${state.get().controls.allow_ips.join(', ')}. This list narrows it further. One IP or range per line.`
          : 'Leave empty to allow any address. One IP or range per line, for example 10.0.0.0/8.',
          html`<div class="ctl-ips"><textarea class="input mono" rows="3" placeholder="Any address" aria-label="Allowed networks"
            prop:value=${() => get<string[]>('security.controls_ips').join('\n')} on:change=${networks}></textarea>
            ${when(ipError, () => html`<span class="ctl-err">${ipError}</span>`)}</div>`)}
      </section>
    </div></div>` as HTMLElement;
}
