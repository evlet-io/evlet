// System and Backups: read only. The instance's identity and runtime, the framework migration ledger and the
// backup sets on disk (GET /api/_controls/system). Backing up, migrating and restoring run from the server shell
// (docs/cli.md), so these pages show the command to copy instead of a button.

import { html } from '../dom';
import { cell, onCleanup } from '../reactive';
import { Button, EmptyState, Icon, StatusPill } from '../ui/base';
import { copyText, toast } from '../ui/layers';
import { Callout, Head, plural, stamp, type ControlsContext } from './app';
import type { SystemInfo } from './client';
import { message } from '../ui/settings-helpers';
import { size } from './sites';

function useSystem(ctx: ControlsContext) {
  const info = cell<SystemInfo | null>(null), failed = cell('');
  let alive = true;
  onCleanup(() => { alive = false; });
  const load = async () => {
    try { const value = await ctx.api.system(); if (alive) { info.set(value); failed.set(''); } }
    catch (failure) { if (alive) failed.set(message(failure)); }
  };
  void load();
  return { info, failed, load };
}

const copyButton = (value: string, what: string) => html`<button type="button" class="icon-btn" aria-label=${`Copy ${what}`}
  on:click=${() => void copyText(value, what)}>${Icon('copy', { size: 'sm' })}</button>`;

/** A shell command with a copy button. */
export const Shell = (command: string) => html`<div class="ctl-line"><pre class="ctl-pre grow"><code>${command}</code></pre>${copyButton(command, 'the command')}</div>`;

const uptime = (started: number) => {
  const minutes = Math.max(0, Math.floor(Date.now() / 1000 - started) / 60 | 0);
  const days = Math.floor(minutes / 1440), hours = Math.floor(minutes % 1440 / 60);
  return days ? `${days} d ${hours} h` : `${hours} h ${String(minutes % 60).padStart(2, '0')} m`;
};

export function SystemPage(ctx: ControlsContext): HTMLElement {
  const s = () => ctx.state.get();
  const { info, failed } = useSystem(ctx);
  const kv = (label: string, value: () => unknown, copy?: () => string | null | undefined, mono = true) => html`<dt>${label}</dt>
    <dd class=${mono ? 'mono' : ''}>${() => value() as string}</dd><dd class="act">${() => copy?.() ? copyButton(copy()!, `the ${label.toLowerCase()}`) : null}</dd>`;
  const waiting = () => info.get()?.migrations.filter(step => !step.applied_at) ?? [];
  return html`<div>
    ${Head('System', 'Identity, runtime and database state of this instance. Backups and migrations run from the server shell; this page shows the commands.')}
    ${() => failed.get() ? Callout('err', 'info', failed.get()) : null}
    <div class="ctl-cols">
      <div class="ctl-stack">
        <section class="ctl-card"><div class="ctl-card-head"><div><h2>Identity &amp; runtime</h2></div></div>
          <dl class="ctl-props">
            ${kv('Name', () => s().instance.name, undefined, false)}
            ${kv('Primary host', () => s().instance.host, () => s().instance.host)}
            ${() => s().instance.id ? kv('Instance id', () => s().instance.id, () => s().instance.id) : null}
            ${() => s().instance.project ? kv('Project id', () => s().instance.project, () => s().instance.project) : null}
            ${() => info.get()?.mode ? html`<dt>Mode</dt><dd>${StatusPill({ label: info.get()!.mode!, tint: info.get()!.mode === 'production' ? 'rose' : 'amber' })}</dd><dd></dd>` : null}
            ${kv('Evlet', () => info.get()?.evlet ?? (s().instance.evlet || '…'))}
            ${kv('Config version', () => s().instance.version)}
            ${kv('Python', () => info.get()?.python ?? '…')}
            ${() => s().instance.slug ? kv('Instance folder', () => `instances/${s().instance.slug}`) : null}
            ${() => info.get() ? html`<dt>Started</dt><dd>${stamp(info.get()!.started)}<span class="muted">&nbsp;· up ${uptime(info.get()!.started)}</span></dd><dd></dd>` : null}
            ${kv('Your address', () => s().client || 'unknown')}
          </dl></section>
        <section class="ctl-card"><div class="ctl-card-head"><div><h2>Framework migrations</h2>
          <p>${() => !info.get() ? 'Loading…' : waiting().length ? `${plural(waiting().length, 'step')} waiting` : `All ${info.get()!.migrations.length} steps applied`}</p></div></div>
          ${() => waiting().length && info.get()?.commands ? html`<div class="ctl-pad">${Callout('warn', 'database', 'Stop the server, then run this on the server. It takes a backup first.')}${Shell(info.get()!.commands!.migrate)}</div>` : null}
          <div class="table-wrap"><table class="dt ctl-table"><thead><tr><th>Step</th><th>State</th><th>Applied</th><th>By Evlet</th></tr></thead>
            <tbody>${() => (info.get()?.migrations ?? []).slice().reverse().map(step => html`<tr><td class="mono" title=${step.summary}>${step.name}</td>
              <td>${step.applied_at ? StatusPill({ label: 'Applied', tint: 'green' }) : StatusPill({ label: 'Waiting', tint: 'amber' })}</td>
              <td class="muted num">${stamp(step.applied_at)}</td><td class="mono muted">${step.evlet_version ?? '—'}</td></tr>`)}</tbody></table></div>
          <p class="muted ctl-small ctl-pad">App migrations are listed under <a class="ctl-link" href=${ctx.router.href('apps', {})}>Apps</a>, with the command for each waiting one.</p></section>
      </div>
      <div class="ctl-stack">
        ${BackupsCard(ctx, info, true)}
        <section class="ctl-card"><div class="ctl-card-head"><div><h2>From the server shell</h2><p>These change the instance, so they never run from the browser</p></div></div>
          <div class="ctl-pad">${() => info.get()?.commands ? html`<div class="ctl-stack">${Shell(info.get()!.commands!.ids)}${Shell(info.get()!.commands!.backup)}
            ${Shell(info.get()!.commands!.migrate)}${Shell(`evlet controls grant ${info.get()!.instance} <username>`)}</div>`
            : html`<p class="muted ctl-small">This application is built in Python, not installed with <code>evlet install</code>, so it has no instance commands.</p>`}</div></section>
      </div>
    </div></div>` as HTMLElement;
}

function BackupsCard(ctx: ControlsContext, info: ReturnType<typeof useSystem>['info'], compact: boolean): HTMLElement {
  const list = () => info.get()?.backups;
  return html`<section class="ctl-card"><div class="ctl-card-head"><div><h2>Backups ${() => list()?.length ? html`<span class="chip">${list()!.length}</span>` : null}</h2>
      <p>${() => list() === null ? 'Not available' : `In instances/${info.get()?.instance}/data/backups`}</p></div>
      ${compact ? html`<a class="ctl-link" href=${ctx.router.href('backups', {})}>All ${Icon('arrow-right', { size: 'xs' })}</a>` : null}</div>
    ${() => {
      const value = info.get();
      if (!value) return html`<div class="ctl-empty">Loading…</div>`;
      if (value.backups === null) return html`<div class="ctl-empty">This application is built in Python, not installed as an instance, so it has no <code>evlet backup</code>. Back up its database file with your own tools.</div>`;
      if (!value.backups.length) return html`<div class="ctl-empty">No backups yet. Run <code>${value.commands?.backup}</code> on the server.</div>`;
      const rows = compact ? value.backups.slice(0, 5) : value.backups;
      return html`<div class="table-wrap"><table class="dt ctl-table"><thead><tr><th>Backup</th><th>When</th><th class="r">Size</th>${compact ? null : html`<th>Kept with it</th><th></th>`}</tr></thead><tbody>
        ${rows.map(row => html`<tr><td class="mono">${row.name.replace(/\.sqlite3$/, '')}</td><td class="muted num">${stamp(row.at)}</td><td class="r num">${size(row.bytes)}</td>
          ${compact ? null : html`<td>${row.archive ? html`<span class="chip">${row.archive === 'files' ? 'Files and sites' : 'Sites'}</span>` : html`<span class="muted">Database only</span>`}</td>
          <td class="r">${Button({ label: 'Restore command', icon: 'terminal', size: 'small', onClick: () => void copyText(row.restore, 'the restore command') })}</td>`}</tr>`)}
        </tbody></table></div>`;
    }}</section>` as HTMLElement;
}

export function BackupsPage(ctx: ControlsContext): HTMLElement {
  const { info, failed, load } = useSystem(ctx);
  return html`<div>
    ${Head('Backups', 'The backup sets of this instance: its SQLite files, and the sites or uploaded files kept with them. Backing up and restoring run from the server shell.',
      Button({ label: 'Refresh', icon: 'rotate-ccw', onClick: () => void load().then(() => toast('Backups listed again')) }))}
    ${() => failed.get() ? Callout('err', 'info', failed.get()) : null}
    <div class="ctl-stack">
      ${BackupsCard(ctx, info, false)}
      ${() => info.get()?.commands ? html`<section class="ctl-card"><div class="ctl-card-head"><div><h2>Back up and restore</h2><p>On the server, as the user that runs the instance</p></div></div>
        <div class="ctl-pad ctl-stack"><div><p class="muted ctl-small">Make a backup now. Add <code>--with-files</code> to keep uploaded files too.</p>${Shell(info.get()!.commands!.backup)}</div>
          <div><p class="muted ctl-small">Restore one: stop the server first. It keeps a safety copy of the current database. Each backup above copies its own command.</p>${Shell(info.get()!.commands!.restore)}</div>
          ${Callout('info', 'lock', 'The secret key (secret.key) is never in a backup. Keep it apart from the database copies; without it, saved connector secrets and two-step sign-in cannot be read.')}</div></section>`
        : info.get() ? html`<section class="ctl-card">${EmptyState({ icon: 'hard-drive', tint: 'slate', title: 'No instance backups', text: 'This application is not an installed instance.' })}</section>` : null}
    </div></div>` as HTMLElement;
}
