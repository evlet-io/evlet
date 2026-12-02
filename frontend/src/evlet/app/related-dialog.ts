// A relation's records in a dialog, opened from its badge on the record page (docs/reference/ui-record-page.md).
// Pages come from the relation route; a search goes to the list route with the same Link condition, so the
// role's model, row and field permissions apply to both.

import { html, when } from '../dom';
import { ApiError, type RecordData } from '../api';
import { batch, cell, onCleanup } from '../reactive';
import { can } from '../model/schema';
import { Button, IconButton, SearchInput } from '../ui/base';
import { openModal } from '../ui/layers';
import { DataTable, type Column } from '../ui/table';
import type { AppContext } from './context';
import { filterBuilder, filterFields, StandardFilters } from './filters';
import { cellView, changes } from './list-page';
import { listFields, titleOf, type RelationSchema, type ScreenModel } from './meta';
import { rangeText } from './related-data';

/** Rows the dialog shows at a time. */
export const RELATED_DIALOG_PAGE = 20;

/** The list of `target` filtered to the records whose `link` points to `id`, in the list's own ?f= form;
 * null when the list cannot filter on that field for this role. */
export function relatedListHref(ctx: AppContext, target: ScreenModel, link: string, id: string) {
  if (!filterFields(ctx.schema, target).some(field => field.key === link)) return null;
  return ctx.router.href('list', { model: target.name }, { f: JSON.stringify([[link, 'eq', id]]) });
}

/** Opens the records of `relation` that point to record `id` of `model`. Returns close. */
export function openRelated(ctx: AppContext, model: string, id: string, relation: RelationSchema, target: ScreenModel): () => void {
  const rows = cell<RecordData[]>([]), total = cell<number | null>(null), offset = cell(0), problem = cell('');
  const typed = cell(''), query = cell('');
  // The related model's standard filters (standard_filter=True), less the Link this dialog fixes.
  const filters = filterBuilder(ctx.schema, target, undefined);
  let asked = 0;
  const load = (start: number) => {
    const ticket = ++asked;
    offset.set(start);
    const page = { limit: RELATED_DIALOG_PAGE, offset: start };
    const q = query.peek().trim();
    const more = filters.server.peek();
    const read = q || more.length ? ctx.api.list(target.name, { ...page, filters: [[relation.link, 'eq', id], ...more], q: q || undefined })
      : ctx.api.related(model, id, relation.name, page);
    void read.then(result => {
      if (ticket !== asked) return;
      batch(() => { rows.set(result.items); total.set((result as { total?: number }).total ?? result.items.length); problem.set(''); });
    }, error => { if (ticket === asked) batch(() => { rows.set([]); total.set(0); problem.set(error instanceof ApiError ? error.message : 'Not loaded.'); }); });
  };
  const open = (row: RecordData) => { close(); void ctx.router.go('record', { model: target.name, id: String(row.id) }); };
  // Every list column but the Link back to this record: wide sets scroll sideways inside the dialog.
  const columns: Column<RecordData>[] = listFields(target).filter(meta => meta.name !== relation.link).map((meta, index) => ({
    key: meta.name, label: meta.label, width: index === 0 ? 220 : 160, value: (row: RecordData) => row[meta.name],
    align: ['currency', 'decimal', 'integer', 'percent'].includes(meta.type) ? 'right' : 'left', sortable: false,
    render: index === 0 ? (row: () => RecordData) => html`<a class="ev-row-link" href=${() => ctx.router.href('record', { model: target.name, id: String(row().id) })}
      on:click=${(event: MouseEvent) => { if (event.metaKey || event.ctrlKey || event.shiftKey || event.button) return; event.preventDefault(); open(row()); }}>${() => titleOf(target, row())}</a>`
      : (row: () => RecordData) => cellView(ctx, target, meta, row),
  }));
  const none = () => query.get().trim() || filters.active.get().length ? 'No records match the search.' : `No ${relation.label.toLowerCase()} yet.`;
  const listHref = relatedListHref(ctx, target, relation.link, id);
  const creatable = can(target, 'create');
  const close = openModal({
    title: relation.label, className: 'ev-rel-dialog', narrow: true,
    body: () => {
      let typing: ReturnType<typeof setTimeout> | undefined;
      changes(() => typed.get(), () => { clearTimeout(typing); typing = setTimeout(() => { query.set(typed.peek()); load(0); }, 250); });
      changes(() => filters.server.get(), () => load(0));
      onCleanup(() => clearTimeout(typing));
      load(0);
      return html`<div class="ev-rel-dialog-top">${SearchInput({ value: typed, placeholder: `Search ${relation.label.toLowerCase()}` })}${StandardFilters(filters, ctx.links, relation.link)}</div>
        ${() => problem.get() ? html`<p class="muted ev-block-note">${problem.get()}</p>` : null}
        ${when(() => total.get() === null, () => html`<p class="muted ev-block-note" role="status">Loading…</p>`)}
        ${when(() => total.get() === 0 && !problem.get(), () => html`<p class="ev-related-empty">${none}</p>`)}
        ${when(() => Boolean(total.get()), () => html`<div class="ev-rel-dialog-table">${DataTable<RecordData>({ columns, rows, key: row => row.id, label: relation.label,
          onOpen: open, height: 420, empty: () => html`<span class="muted">${none}</span>` })}</div>`)}
        ${when(() => (total.get() ?? 0) > RELATED_DIALOG_PAGE, () => html`<div class="ev-pager"><span class="muted num">${() => rangeText(offset.get(), rows.get().length, total.get() ?? 0)}</span>
          ${IconButton({ icon: 'chevron-left', tip: 'Previous page', size: 'small', disabled: () => offset.get() === 0, onClick: () => load(Math.max(0, offset.peek() - RELATED_DIALOG_PAGE)) })}
          ${IconButton({ icon: 'chevron-right', tip: 'Next page', size: 'small', disabled: () => offset.get() + RELATED_DIALOG_PAGE >= (total.get() ?? 0), onClick: () => load(offset.peek() + RELATED_DIALOG_PAGE) })}</div>`)}`;
    },
    footer: done => html`<span class="grow"></span>
      ${listHref ? Button({ label: 'Go to list', icon: 'list', onClick: () => { done(); void ctx.router.navigate(listHref); } }) : null}
      ${creatable ? Button({ label: 'New', icon: 'plus', variant: 'primary', onClick: () => { done(); void ctx.router.go('create', { model: target.name }, { [relation.link]: id }); } }) : null}`,
  });
  return close;
}
