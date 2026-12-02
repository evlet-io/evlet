// Autofocus for new records and prompts. initialFocusField() chooses the field; autofocusForm() focuses it once
// shown, only with a fine pointer (a phone would open its keyboard) and only if the focus has not moved meanwhile.

import { untrack } from '../reactive';
import { keyboardFirst } from './core';
import type { FieldLike } from './fields';

/** One section of a form in screen order: its fields, and whether it is open (a closed section is skipped). */
export interface FocusSection { fields: FieldLike[]; open?: boolean }

/**
 * The field a new form focuses first, or null: Meta.focus when it shows and can be edited in an open section,
 * else the first such field in screen order.
 */
export function initialFocusField(model: { name: string; focus?: string | null }, layout: FocusSection[]): string | null {
  const open = layout.filter(section => section.open !== false);
  if (model.focus) {
    const chosen = open.flatMap(section => section.fields).find(field => field.meta.name === model.focus);
    if (chosen && takesFocus(chosen)) return chosen.meta.name;
  }
  for (const section of open) {
    const found = section.fields.find(takesFocus);
    if (found) return found.meta.name;
  }
  return null;
}

/** A form's sections in the order `shown` names them; with no match, the form's own order. */
export function layoutFocusOrder<S extends { label: string }>(sections: readonly S[], shown: readonly string[] | null): S[] {
  if (!shown) return [...sections];
  const ordered = shown.flatMap(label => sections.filter(section => section.label === label));
  return ordered.length ? ordered : [...sections];
}

function takesFocus(field: FieldLike): boolean {
  const meta = field.meta;
  if (meta.hidden || meta.read_only || field.calculated || (meta.compute !== null && meta.compute !== undefined)) return false;
  return untrack(() => field.editable.get() && field.rules.get().visible);
}

// The control that takes typing inside a field block. Never the ? tooltip or a rich text toolbar button.
const CONTROL = 'input:not([type=hidden]):not(:disabled), select:not(:disabled), textarea:not(:disabled), [contenteditable="true"], '
  + 'button.in-select:not(:disabled), button.in-link:not(:disabled), button[role=switch]:not(:disabled), .in-multi button:not(:disabled)';

/**
 * Focus a form's first field once `root` is on the page, unless on a touch device or the focus moved away from
 * `before` (or the form's container) meanwhile. Returns a cancel function.
 */
export function autofocusForm(root: HTMLElement, choose: () => string | null, before: Element | null = document.activeElement): () => void {
  let cancelled = false, frames = 0;
  const free = () => {
    const now = document.activeElement;
    return !now || now === document.body || now === document.documentElement || now === before || now === root || now.contains(root);
  };
  const attempt = () => {
    if (cancelled) return;
    // A page is drawn before the router puts it on screen: wait a few frames for that.
    if (!root.isConnected) { if (++frames < 10) requestAnimationFrame(attempt); return; }
    if (!keyboardFirst() || !free()) return;
    const name = choose();
    if (!name) return;
    const block = root.querySelector<HTMLElement>(`[data-field="${CSS.escape(name)}"]`);
    if (!block || block.closest('[hidden],[inert]')) return;
    block.querySelector<HTMLElement>(CONTROL)?.focus();
  };
  queueMicrotask(attempt);
  return () => { cancelled = true; };
}
