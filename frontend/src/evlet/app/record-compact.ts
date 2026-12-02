// Parts of the compact record page: key cards, "more information" rows and summary texts. Nothing here knows a model.

import { html, when, type Child } from '../dom';
import { cell, derive, effect, untrack, type Readable } from '../reactive';
import { Icon, StatCard, type StatProps } from '../ui/base';
import { uid } from '../ui/core';
import { isEmpty, type Folds } from '../ui/fold';
import { moneyMeta, type FieldLike, type LinkSource } from '../ui/fields';
import { formatOf } from './meta';
import { plainOf } from '../richtext/html';

/** The key cards (Meta.cards). data-count lets the narrow layout (screens.css) lay them out per row. */
export function CardRow(stats: StatProps[]): HTMLElement {
  const shown = stats.slice(0, 5).map(stat => ({ ...stat, note: undefined }));
  return html`<div class="sum ev-cards" data-count=${String(shown.length)} style:--cards=${String(shown.length)}>${shown.map(StatCard)}</div>` as HTMLElement;
}

/** A record image's picture when the value is a URL, path or {url}; null for an attachment id. */
export function imageSource(value: unknown): string | null {
  const url = typeof value === 'string' ? value : value && typeof value === 'object' && typeof (value as { url?: unknown }).url === 'string' ? (value as { url: string }).url : '';
  return /^(https?:\/\/|\/(?!\/)|data:image\/)/i.test(url.trim()) ? url.trim() : null;
}

/** The record image left of the title: a square thumbnail, or a round avatar for a person. Nothing without a picture. */
export function RecordImage(source: () => string | null, props: { round: boolean; label: () => string }): Child {
  return () => {
    const src = source();
    return src ? html`<img class="doc-img-pic" class:round=${props.round} src=${src} alt=${props.label} width="36" height="36" loading="lazy" />` : null;
  };
}

/** A field's value as plain text for a one-line summary: a Link as its record's title, rich text as text. */
export function valueText(field: FieldLike, links: LinkSource | null): string {
  const meta = field.meta, value = field.value.get();
  if (isEmpty(value)) return '';
  if (meta.type === 'link' && meta.target && links) return links.title(meta.target, String(value)).get() ?? '…';
  if (meta.type === 'richtext') return plainOf(String(value)).replace(/\s+/g, ' ').trim();
  // Money in the record's currency at its decimals (KWD 3, JPY 0).
  const text = formatOf(moneyMeta(field, links)(), value).replace(/\s+/g, ' ').trim();
  const unit = (meta.type === 'integer' || meta.type === 'decimal') && meta.suffix ? (meta.suffix === '%' ? '%' : ` ${meta.suffix}`) : '';
  return text + unit;
}

/** "Label: value · Label: Not set · ..." over the fields that apply. Only null or '' reads Not set. */
export function fieldsSummary(fields: FieldLike[], links: LinkSource | null): string {
  return fields.filter(field => field.rules.get().visible).map(field => `${field.meta.label}: ${valueText(field, links) || 'Not set'}`).join(' · ');
}

/** "3 rows", "1 row" or "No rows". */
export const rowsText = (count: number) => count ? `${count} ${count === 1 ? 'row' : 'rows'}` : 'No rows';

/** The singular of a table's label for "Add milestone": a trailing s goes; anything else reads "row". */
export function rowNoun(label: string): string {
  return /[^s]s$/i.test(label) ? label.slice(0, -1).toLowerCase() : 'row';
}

export interface MoreRowProps {
  title: string;
  description?: string;
  /** Shown on one line while the row is closed. Empty: "Nothing filled in". */
  summary: () => string;
  /** The content, drawn the first time the row opens (or at once with eager). */
  body: () => Child;
  folds: Folds;
  /** Whether it starts open before the person chose. */
  start: boolean;
  /** Drawn at once even while closed, so a field inside can be revealed and its errors counted. */
  eager?: boolean;
  /** Fields inside: an error opens the row and shows a count while it is closed. */
  fields?: FieldLike[];
  /** Text shown while closed with nothing to summarise. */
  none?: string;
  /** A table: the title, description and tools run on one line across the top and the content takes the full width. */
  wide?: boolean;
  /** Tools at the end of a wide row's heading (a table's Focus and Columns), shown while the row is open. */
  tools?: () => Child;
}

/** One "more information" row: heading on the left, content (or its summary while closed) on the right; a wide row
 * puts its heading across the top. Open or closed is kept like a section's. */
export function MoreRow(props: MoreRowProps): HTMLElement {
  const { folds, title } = props;
  const open = folds.open(title, props.start);
  const drawn = cell(props.eager || untrack(() => open.get()));
  effect(() => { if (open.get()) drawn.set(true); });
  const fields = props.fields ?? [];
  const errors = derive(() => fields.filter(field => field.error.get()).length);
  let before = untrack(() => errors.get());
  effect(() => {
    const now = errors.get();
    if (now > before && !untrack(() => open.get())) untrack(() => folds.reveal(title));
    before = now;
  });
  const id = uid('more'), head = uid('more-h');
  const summary: Readable<string> = derive(() => open.get() ? '' : props.summary());
  return html`<section class="ev-more-row" class:closed=${() => !open.get()} class:ev-more-wide=${Boolean(props.wide)} aria-labelledby=${head} data-section=${title}
    on:ev-reveal=${() => folds.reveal(title)}>
    <div class="ev-more-l">
      <button type="button" class="ev-more-toggle" id=${head} aria-expanded=${() => String(open.get())} aria-controls=${id}
        on:click=${() => folds.toggle(title, !untrack(() => open.get()))}>${Icon('chevron-down', { size: 'xs', className: 'ev-more-chev' })}<span>${title}</span></button>
      ${props.description ? html`<p class="ev-more-desc">${props.description}</p>` : null}
      <span class="badge fs-err" hidden=${() => !errors.get()}>${() => errors.get() ? `${errors.get()} ${errors.get() === 1 ? 'error' : 'errors'}` : ''}</span>
      ${props.wide ? html`<p class="ev-more-sum ev-more-sum-w" hidden=${() => open.get()}>${() => summary.get() || html`<span class="ev-more-none">${props.none ?? 'Nothing filled in'}</span>`}</p>
        <span class="ev-more-tools" hidden=${() => !open.get()}>${() => props.tools?.() ?? null}</span>` : null}
    </div>
    <div class="ev-more-r">
      <p class="ev-more-sum" hidden=${() => open.get() || Boolean(props.wide)} title=${() => summary.get() || null}>${() => summary.get() || html`<span class="ev-more-none">${props.none ?? 'Nothing filled in'}</span>`}</p>
      <div class="ev-more-body" id=${id} hidden=${() => !open.get()}>${when(() => drawn.get(), props.body)}</div>
    </div></section>` as HTMLElement;
}
