// Sites: the static sites this instance keeps (docs/sites.md), on the site routes (/api/_sites), which need
// "Manage sites" whatever page calls them. Publish turns the draft into a release and serves it; roll back serves an
// earlier release. Both ask first and are audited by the server. Files are written through the site tools.

import { html, when } from '../dom';
import { ApiError } from '../api';
import { cell, onCleanup } from '../reactive';
import { Button, EmptyState, Icon, StatusPill } from '../ui/base';
import { DialogFooter, openModal, toast } from '../ui/layers';
import { Callout, Head, stamp, type ControlsContext } from './app';
import type { SiteRelease, SiteRow } from './client';
import { message } from '../ui/settings-helpers';

/** 4.1 MB, 812 KB, 96 B. */
export const size = (bytes: number | null) => bytes === null ? '—' : bytes >= 1e6 ? `${(bytes / 1e6).toFixed(1)} MB` : bytes >= 1e3 ? `${Math.round(bytes / 1e3)} KB` : `${bytes} B`;

export function SitesPage(ctx: ControlsContext): HTMLElement {
  const sites = cell<SiteRow[] | null>(null), problem = cell<{ title: string; text: string } | null>(null);
  const selected = cell(''), releases = cell<SiteRelease[] | null>(null), busy = cell(false);
  let alive = true, ticket = 0;
  onCleanup(() => { alive = false; });
  const loadReleases = async (name: string) => {
    const mine = ++ticket;
    releases.set(null);
    try { const items = await ctx.api.siteReleases(name); if (alive && mine === ticket) releases.set(items); }
    catch (failure) { if (alive && mine === ticket) { releases.set([]); toast(message(failure), { tone: 'error' }); } }
  };
  const load = async (keep = selected.peek()) => {
    try {
      const items = await ctx.api.sites();
      if (!alive) return;
      sites.set(items);
      const name = items.some(item => item.name === keep) ? keep : items[0]?.name ?? '';
      selected.set(name);
      if (name) await loadReleases(name);
    } catch (failure) {
      if (!alive) return;
      const status = failure instanceof ApiError ? failure.status : 0;
      problem.set(status === 403 ? { title: 'Managing sites needs the Manage sites flag', text: 'Admins always have it. For another role, an admin turns on Manage sites in Roles & permissions.' }
        : status === 404 ? { title: 'This instance has no sites', text: 'Sites are made with evlet site create on the server, or by an assistant through the site tools.' }
        : { title: 'Sites could not load', text: message(failure) });
    }
  };
  void load();
  const pick = (name: string) => { selected.set(name); void loadReleases(name); };
  const site = () => sites.get()?.find(item => item.name === selected.get()) ?? null;

  const publish = (row: SiteRow) => {
    const note = cell('');
    openModal({ title: `Publish ${row.name}?`, icon: 'upload', tint: 'teal', narrow: true,
      body: () => html`<p class="ctl-confirm">The draft becomes a new release and is served at once${row.hosts.length ? html` on <span class="mono">${row.hosts.join(', ')}</span>` : ''}.
        You can roll back to the release served now.</p>
        <div class="ctl-field"><label for="ctl-site-note">Release note</label><input class="input" id="ctl-site-note" maxlength="500" placeholder="What changed"
          prop:value=${note} on:input=${(event: Event) => note.set((event.target as HTMLInputElement).value)}></div>`,
      footer: close => DialogFooter({ cancel: close, submit: { label: () => busy.get() ? 'Publishing…' : 'Publish', icon: 'upload', disabled: busy, onClick: async () => {
        busy.set(true);
        try { const made = await ctx.api.publishSite(row.name, note.peek().trim()); close(); toast(`${row.name}: published ${made.release}`); await load(row.name); }
        catch (failure) { toast(message(failure), { tone: 'error' }); }
        finally { busy.set(false); }
      } } }) });
  };
  const rollback = (row: SiteRow, release: SiteRelease) => openModal({ title: `Roll ${row.name} back?`, icon: 'rotate-ccw', tint: 'amber', narrow: true,
    body: () => html`<p class="ctl-confirm">Release <span class="mono">${release.release}</span>${release.note ? ` (${release.note})` : ''} is served again at once, instead of
      <span class="mono">${row.current_release ?? 'nothing'}</span>. The newer release stays in the list.</p>`,
    footer: close => DialogFooter({ cancel: close, submit: { label: () => busy.get() ? 'Rolling back…' : 'Roll back', icon: 'rotate-ccw', variant: 'danger', disabled: busy, onClick: async () => {
      busy.set(true);
      try { await ctx.api.rollbackSite(row.name, release.release); close(); toast(`${row.name} serves ${release.release}`); await load(row.name); }
      catch (failure) { toast(message(failure), { tone: 'error' }); }
      finally { busy.set(false); }
    } } }) });

  const dot = (row: SiteRow) => row.problem ? 'ctl-dot err' : row.current_release ? 'ctl-dot ok' : 'ctl-dot';
  return html`<div>
    ${Head('Sites', 'Static sites kept by this instance. Publish turns the draft into a release; roll back serves an earlier one at once. Roles with Manage sites can do this.')}
    ${() => {
      if (problem.get()) return html`<section class="ctl-card">${EmptyState({ icon: 'layers', tint: 'slate', title: problem.get()!.title, text: problem.get()!.text })}</section>`;
      const list = sites.get();
      if (!list) return html`<section class="ctl-card"><div class="ctl-empty">Loading sites…</div></section>`;
      if (!list.length) return html`<section class="ctl-card">${EmptyState({ icon: 'layers', tint: 'slate', title: 'No sites yet',
        text: 'Make one with evlet site create on the server, or ask an assistant with the site tools.' })}</section>`;
      return html`<div class="ctl-split2">
        <section class="ctl-card" aria-label="Sites"><div class="ctl-card-head"><div><h2>Sites</h2></div></div>
          <div role="listbox" aria-label="Sites">${list.map(row => html`<button type="button" class="ctl-site" class:on=${() => selected.get() === row.name} role="option"
            aria-selected=${() => String(selected.get() === row.name)} on:click=${() => pick(row.name)}>${Icon('layers', { size: 'sm' })}
            <span class="t"><b>${row.name}</b><span>${row.hosts.length ? row.hosts.join(', ') : 'no host'}</span></span>
            <span class="chip">${`${row.releases} release${row.releases === 1 ? '' : 's'}`}</span><span class=${dot(row)} aria-hidden="true"></span></button>`)}</div></section>
        ${() => { const row = site(); if (!row) return null; return html`<section class="ctl-card" aria-label=${`Site ${row.name}`}>
          <div class="ctl-card-head"><div class="ctl-line"><h2 class="mono">${row.name}</h2><span class="chip">${row.routing}</span></div>
            <span class="ctl-line"><span class="muted ctl-small ctl-hide-sm">${row.current_release ? html`Serving <span class="mono">${row.current_release}</span>` : 'Nothing published'}</span>
            ${Button({ label: 'Publish draft', icon: 'upload', variant: 'primary', size: 'small', onClick: () => publish(row) })}</span></div>
          ${row.problem ? html`<div class="ctl-pad">${Callout('err', 'triangle-alert', row.problem)}</div>` : null}
          ${() => { const items = releases.get(); return items === null ? html`<div class="ctl-empty">Loading releases…</div>` : items.length
            ? html`<div class="table-wrap"><table class="dt ctl-table"><thead><tr><th>Release</th><th>Note</th><th class="r">Files</th><th class="r">Size</th><th>By</th><th>When</th><th></th></tr></thead><tbody>
              ${items.map(release => html`<tr><td><span class="mono">${release.release}</span> ${release.current ? StatusPill({ label: 'current', tint: 'teal' }) : null}</td>
                <td class="wrap">${release.note || html`<span class="muted">—</span>`}</td><td class="r num">${release.files ?? '—'}</td><td class="r num">${size(release.bytes)}</td>
                <td>${release.published_by ?? '—'}</td><td class="muted num">${stamp(release.published_at)}</td>
                <td class="r">${release.current ? null : Button({ label: 'Roll back', icon: 'rotate-ccw', size: 'small', onClick: () => rollback(row, release) })}</td></tr>`)}
              </tbody></table></div>`
            : html`<div class="ctl-empty">No releases yet. Publish the draft to serve it.</div>`; }}
          ${when(() => !row.hosts.length, () => html`<div class="ctl-pad">${Callout('info', 'globe', html`No host serves this site. Add one in <a class="ctl-link" href=${ctx.router.href('routing', {})}>Hosts &amp; routing</a>.`)}</div>`)}
        </section>`; }}</div>`;
    }}
  </div>` as HTMLElement;
}
