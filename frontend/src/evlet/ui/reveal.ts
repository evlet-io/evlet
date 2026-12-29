// A form's fields in a grid, and finding one of them: after a refused save, or from a #field address.

import { html } from '../dom';
import { untrack } from '../reactive';
import type { FieldLike } from './fields';

/** Empty as a form counts it: no value, blank text, no items. */
export function isEmpty(value: unknown): boolean {
  return value === null || value === undefined || (typeof value === 'string' && value.trim() === '') || (Array.isArray(value) && value.length === 0);
}

/** Long text takes the full width of a form. */
export const isWide = (meta: { type: string }) => meta.type === 'longtext' || meta.type === 'richtext';

/** A form's fields in their order, across then down; null without any. */
export const fieldsGrid = (nodes: Node[]): HTMLElement | null => nodes.length ? html`<div class="fs-g">${nodes}</div>` as HTMLElement : null;

/** Scroll to a field and focus it. Returns whether the field was found. */
export function revealField(root: ParentNode, name: string, options: { focus?: boolean } = {}): boolean {
  const target = root.querySelector<HTMLElement>(`[data-field="${CSS.escape(name)}"]`);
  if (!target) return false;
  target.scrollIntoView?.({ block: 'center' });
  if (options.focus !== false) {
    // An editable control first; a read-only or calculated value (out of the Tab order) still takes focus from here.
    const control = target.querySelector<HTMLElement>('input:not([type=hidden]):not(:disabled), select:not(:disabled), textarea:not(:disabled), button:not(:disabled), [tabindex]:not([tabindex="-1"])')
      ?? target.querySelector<HTMLElement>('.fval') ?? target.querySelector<HTMLElement>('[tabindex]');
    control?.focus();
  }
  return true;
}

/** After a refused save: scroll to and focus the first field with an error. */
export function revealFirstError(root: ParentNode, fields: FieldLike[]): boolean {
  const failed = fields.find(field => untrack(() => field.error.get()) && root.querySelector(`[data-field="${CSS.escape(field.meta.name)}"]`));
  return failed ? revealField(root, failed.meta.name) : false;
}
