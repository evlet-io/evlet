// Edit in place: InlineValue (save, focus, conflicts, unchanged values), folded sections and field order.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cell } from '../reactive';
import { localField, FieldControl, recordOf, enterMovesToNextField, fieldFor } from '../ui/fields';
import { FormSection, InlineValue, KeyValueList } from '../ui/inline';
import { responses } from './server';
import { backend, id, change, cleanup, key, pick, render } from './ui-helpers';
import { toast } from '../ui/layers';
import { html } from '../dom';
import { Prefs } from '../app/prefs';
import { dragList } from '../ui/draglist';

describe("InlineValue", () => {
  afterEach(() => { vi.useRealTimers(); cleanup(); });
  const flush = () => new Promise(resolve => setTimeout(resolve, 0));

  describe('InlineValue with the record store', () => {
    it('reads first, edits on click, saves one field on Enter with no Save button, and offers Undo', async () => {
      const { store, sent } = backend();
      await store.open(id(1));
      const host = render(() => InlineValue({ field: store.field('title') }));
      const rest = host.querySelector<HTMLButtonElement>('button.fval')!;
      expect(rest.textContent).toContain('Big order');
      expect(rest.getAttribute('aria-label')).toBe('Edit Title');
      rest.click();
      const input = host.querySelector('input')!;
      expect(document.activeElement).toBe(input);
      input.value = 'Bigger order';
      key(input, 'Enter');
      await flush();
      const patch = sent.find(item => item.method === 'PATCH')!;
      expect(patch.body.title).toBe('Bigger order');
      expect(patch.headers['if-match']).toBe(responses.detail.etag);
      expect(host.querySelector('input')).toBeNull();
      expect(host.querySelector('button.fval')!.textContent).toContain(responses.update.body.title);
      const toast = document.querySelector('.toast')!;
      expect(toast.textContent).toContain('Title saved');
      expect(toast.querySelector('button')!.textContent).toBe('Undo');
    });

    it('cancels with Esc and restores the value, without a request', async () => {
      const { store, sent } = backend();
      await store.open(id(1));
      const host = render(() => InlineValue({ field: store.field('title') }));
      host.querySelector<HTMLButtonElement>('button.fval')!.click();
      const input = host.querySelector('input')!;
      input.value = 'Something else';
      key(input, 'Escape');
      expect(host.querySelector('input')).toBeNull();
      expect(store.field('title').value.peek()).toBe('Big order');
      expect(sent.some(item => item.method === 'PATCH')).toBe(false);
      expect(document.activeElement).toBe(host.querySelector('button.fval'));
    });

    it('saves a select as soon as it changes', async () => {
      const { store, sent } = backend();
      await store.open(id(1));
      const host = render(() => InlineValue({ field: store.field('stage') }));
      host.querySelector<HTMLButtonElement>('button.fval')!.click();
      pick(host.querySelector<HTMLElement>('.in-select')!, 'Won');
      await flush();
      expect(sent.find(item => item.method === 'PATCH')!.body.stage).toBe('won');
    });

    it('stays in edit mode with the server message when the save is refused', async () => {
      const { store } = backend([['PATCH', /\/api\/order\/0000000000001$/, { status: 422, etag: null, body: { error: 'Validation failed', fields: { title: 'Use a shorter title' } } }]]);
      await store.open(id(1));
      const host = render(() => InlineValue({ field: store.field('title') }));
      host.querySelector<HTMLButtonElement>('button.fval')!.click();
      const input = host.querySelector('input')!;
      input.value = 'x'.repeat(40);
      key(input, 'Enter');
      await flush();
      expect(host.querySelector('input')).not.toBeNull();
      expect(host.querySelector('[role="alert"]')!.textContent).toBe('Use a shorter title');
      expect(document.querySelector('.toast')).toBeNull();
    });

    it('shows calculated and locked values read only, with the reason on hover', async () => {
      const { store } = backend();
      await store.open(id(1));
      const host = render(() => KeyValueList([store.field('total')]));
      const value = host.querySelector<HTMLElement>('.fval.ro')!;
      expect(host.querySelector('button.fval')).toBeNull();
      value.dispatchEvent(new FocusEvent('focus'));
      expect(document.querySelector('.tip')!.textContent).toBe('Worked out from the other values');
      expect(host.querySelector('dt')!.id).toBe(value.getAttribute('aria-labelledby'));
    });
  });

  describe('FormSection', () => {
    it('lays out fields with labels, hints and inline values; long text spans both columns', () => {
      const save = vi.fn(() => true);
      const fields = [localField({ name: 'name', type: 'text', label: 'Name', required: true }, 'Al Sahra'), localField({ name: 'notes', type: 'longtext', label: 'Notes' }, 'Line one')];
      const host = render(() => FormSection({ title: 'Details', note: 'Saved as you change them.', fields, save }));
      expect(host.querySelector('section')!.getAttribute('aria-label')).toBe('Details');
      expect(host.querySelectorAll('.ff')).toHaveLength(2);
      expect(host.querySelector('[data-field="notes"]')!.classList.contains('full')).toBe(true);
      host.querySelector<HTMLButtonElement>('[data-field="name"] button.fval')!.click();
      const input = host.querySelector<HTMLInputElement>('[data-field="name"] input')!;
      input.value = 'Al Sahra Trading';
      key(input, 'Enter');
      expect(fields[0].value.peek()).toBe('Al Sahra Trading');
      expect(save).toHaveBeenCalledOnce();
    });

    // Chrome fires focusout (with no relatedTarget) on a focused element as it leaves the page; jsdom
    // does not. A mouse click also focuses the button on mousedown, before the click. Both together are
    // what a person's click does in the browser.
    it('turns each value into its input on a mouse click, field after field and back again', async () => {
      const removeChild = Node.prototype.removeChild;
      Node.prototype.removeChild = function <T extends Node>(this: Node, child: T): T {
        const active = document.activeElement;
        if (active && active !== document.body && child.contains(active)) active.dispatchEvent(new FocusEvent('focusout', { bubbles: true, relatedTarget: null }));
        return removeChild.call(this, child) as T;
      };
      try {
        const { store } = backend();
        await store.open(id(1));
        const host = render(() => FormSection({ title: 'Details', fields: [store.field('title'), store.field('stage'), store.field('remark')] }));
        const click = (name: string) => {
          const button = host.querySelector<HTMLButtonElement>(`[data-field="${name}"] button.fval`)!;
          button.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
          button.focus();
          button.click();
        };
        const editing = (name: string) => Boolean(host.querySelector(`[data-field="${name}"] .fval-edit`));
        for (const name of ['stage', 'title', 'remark', 'title', 'stage', 'remark']) {
          click(name);
          await flush();
          expect(editing(name), `${name} opens for editing`).toBe(true);
        }
      } finally {
        Node.prototype.removeChild = removeChild;
      }
    });

  });

  describe('one click opens the picker', () => {
    const choice = () => localField({ name: 'kind', type: 'select', label: 'Kind', choices: ['visit', 'repair'] }, 'visit');
    const day = () => localField({ name: 'due', type: 'date', label: 'Due' }, '2026-11-10');
    const text = () => localField({ name: 'note', type: 'text', label: 'Note' }, 'Hello');

    it('opens a Select list and a date picker on the click that starts editing; Esc closes the picker and keeps editing', async () => {
      for (const make of [choice, day]) {
        const host = render(() => InlineValue({ field: make(), save: () => true, confirm: false }));
        host.querySelector<HTMLButtonElement>('button.fval')!.click();
        await flush();
        expect(host.querySelector('.fval-edit')).not.toBeNull();
        const pop = document.querySelector<HTMLElement>('.pop')!;
        expect(pop).not.toBeNull();
        key(pop.querySelector<HTMLElement>('input, button, [tabindex]') ?? pop, 'Escape');
        await flush();
        expect(document.querySelector('.pop')).toBeNull();
        expect(host.querySelector('.fval-edit')).not.toBeNull();
        cleanup();
      }
    });

    it('only focuses a text input, and Tab onto a value opens nothing', async () => {
      const host = render(() => InlineValue({ field: text(), save: () => true, confirm: false }));
      host.querySelector<HTMLButtonElement>('button.fval')!.click();
      await flush();
      expect(document.activeElement).toBe(host.querySelector('.fval-edit input'));
      expect(document.querySelector('.pop')).toBeNull();
      cleanup();
      const other = render(() => InlineValue({ field: choice(), save: () => true, confirm: false }));
      other.querySelector<HTMLButtonElement>('button.fval')!.focus();
      await flush();
      expect(other.querySelector('.fval-edit')).toBeNull();
      expect(document.querySelector('.pop')).toBeNull();
    });
  });

  describe('a Boolean is just its switch', () => {
    const stock = (value: boolean | null, rules = {}) => localField({ name: 'is_stock', type: 'boolean', label: 'Is stock' }, value, rules);

    it('shows only the switch at rest, with no text, edit button or input box, and saves when flipped', async () => {
      const field = stock(true);
      const save = vi.fn(() => true);
      const host = render(() => InlineValue({ field, save, confirm: false }));
      const toggle = host.querySelector<HTMLButtonElement>('[role="switch"]')!;
      expect(toggle.classList.contains('sw-only')).toBe(true);
      expect(toggle.getAttribute('aria-checked')).toBe('true');
      expect(toggle.getAttribute('aria-label')).toBe('Is stock');
      expect(host.textContent!.trim()).toBe('');
      expect(host.querySelector('.fval')).toBeNull();
      expect(host.querySelector('.pen')).toBeNull();
      expect(host.querySelector('.fval-edit')).toBeNull();
      toggle.click();
      await flush();
      expect(field.value.peek()).toBe(false);
      expect(save).toHaveBeenCalledTimes(1);
      expect(toggle.getAttribute('aria-checked')).toBe('false');
      // Still the same switch, so the keyboard focus stays on it.
      expect(host.querySelector('[role="switch"]')).toBe(toggle);
      expect(host.querySelector('.fval-edit')).toBeNull();
    });

    it('keeps the focus on the switch while its save runs, though the record reads as locked then', async () => {
      const field = stock(true);
      let disabledDuringSave: boolean | null = null;
      const host = render(() => InlineValue({ field, confirm: false, save: async () => {
        field.rules.set({ ...field.rules.peek(), locked: true });
        await flush();
        disabledDuringSave = host.querySelector<HTMLButtonElement>('[role="switch"]')!.disabled;
        field.rules.set({ ...field.rules.peek(), locked: false });
        return true;
      } }));
      const toggle = host.querySelector<HTMLButtonElement>('[role="switch"]')!;
      toggle.focus();
      toggle.click();
      await flush(); await flush();
      expect(disabledDuringSave).toBe(false);
      expect(document.activeElement).toBe(toggle);
      expect(field.value.peek()).toBe(false);
    });

    it('shows the switch disabled when the value can not change', () => {
      const field = stock(false, { locked: true });
      const host = render(() => InlineValue({ field, save: () => true, confirm: false }));
      const toggle = host.querySelector<HTMLButtonElement>('[role="switch"]')!;
      expect(toggle.disabled).toBe(true);
      expect(toggle.getAttribute('aria-checked')).toBe('false');
      expect(host.textContent!.trim()).toBe('');
    });

    it('keeps the switch and shows the message when the save is refused', async () => {
      const field = stock(false);
      const host = render(() => InlineValue({ field, save: () => false, confirm: false }));
      host.querySelector<HTMLButtonElement>('[role="switch"]')!.click();
      await flush();
      expect(host.querySelector('[role="alert"]')!.textContent).toContain('not saved');
      expect(host.querySelector('[role="switch"]')).not.toBeNull();
    });
  });
});

describe("unchanged values and InlineValue focus", () => {
  // Regressions from the independent review of the component library.
  afterEach(() => { vi.useRealTimers(); cleanup(); });
  const flush = () => new Promise(resolve => setTimeout(resolve, 0));
  const rowsIn = (host: Element) => [...host.querySelectorAll<HTMLElement>('tbody tr[data-key]')];
  const lastToast = () => [...document.querySelectorAll('.toast')].pop()!;
  const deleteSelected = (host: Element) => {
    [...host.querySelectorAll<HTMLButtonElement>('.g-bar button')].find(button => button.textContent!.includes('Delete'))!.click();
    // Delete asks first; its main action confirms.
    document.querySelector<HTMLButtonElement>('.modal-wrap [data-primary]')!.click();
  };

  describe('unchanged values are not written', () => {
    it('a date-time with seconds survives Enter without a change', () => {
      const field = localField({ name: 'at', type: 'datetime', label: 'At' }, '2026-11-01T10:05:30.123456Z');
      const set = vi.spyOn(field, 'set');
      expect(FieldControl(field).commit()).toBe(true);
      expect(set).not.toHaveBeenCalled();
      expect(field.value.peek()).toBe('2026-11-01T10:05:30.123456Z');
    });

    it('the same instant written another way is not a change', () => {
      const field = localField({ name: 'at', type: 'datetime', label: 'At' }, '2026-11-01T10:05:00.000000Z');
      const set = vi.spyOn(field, 'set');
      const control = FieldControl(field);
      (control.element as HTMLInputElement).value = '01-11-2026 14:05';
      expect(control.commit()).toBe(true);
      expect(set).not.toHaveBeenCalled();
    });

    it('values the server normalized round-trip without writes', () => {
      for (const [type, value] of [['phone', '+971 50 123 4567'], ['url', 'example.com/x'], ['text', '  padded '], ['duration', 'P2DT4H'], ['time', '14:05:30']] as const) {
        const field = localField({ name: 'x', type, label: 'X' }, value);
        const set = vi.spyOn(field, 'set');
        expect(FieldControl(field).commit()).toBe(true);
        expect(set).not.toHaveBeenCalled();
      }
    });

    it('InlineValue does not save or confirm when Enter changes nothing', async () => {
      const field = localField({ name: 'at', type: 'datetime', label: 'At' }, '2026-11-01T10:05:00.000000Z');
      const save = vi.fn(async () => true);
      const host = render(() => InlineValue({ field, save }));
      host.querySelector<HTMLButtonElement>('button.fval')!.click();
      key(host.querySelector('input')!, 'Enter');
      await flush();
      expect(save).not.toHaveBeenCalled();
      expect(document.querySelector('.toast')).toBeNull();
    });
  });

  describe('InlineValue focus and conflicts', () => {
    const setup = () => {
      const field = localField({ name: 't', type: 'text', label: 'Title' }, 'A');
      const save = vi.fn(async () => true);
      const host = render(() => InlineValue({ field, save }));
      const other = document.createElement('button');
      document.body.append(other);
      host.querySelector<HTMLButtonElement>('button.fval')!.click();
      return { field, save, host, other };
    };

    it('leaving without a change lets focus go where the user sent it', async () => {
      const { other } = setup();
      other.focus();
      await flush();
      expect(document.activeElement).toBe(other);
    });

    it('leaving with a change saves and keeps focus where the user went', async () => {
      const { host, other, save } = setup();
      host.querySelector('input')!.value = 'B';
      other.focus();
      await flush();
      expect(save).toHaveBeenCalledOnce();
      expect(document.activeElement).toBe(other);
    });

    it('Enter returns focus to the value after saving', async () => {
      const { host } = setup();
      const input = host.querySelector('input')!;
      input.value = 'B';
      key(input, 'Enter');
      await flush();
      expect(document.activeElement).toBe(host.querySelector('button.fval'));
    });

    it('a conflict says so and offers Reload, keeping the typed value to save again', async () => {
      const { store, sent } = backend([['PATCH', /\/api\/order\/0000000000001$/, 'stale_if_match']]);
      await store.open(id(1));
      const host = render(() => InlineValue({ field: store.field('title') }));
      host.querySelector<HTMLButtonElement>('button.fval')!.click();
      const input = host.querySelector('input')!;
      input.value = 'Other';
      key(input, 'Enter');
      await flush(); await flush();
      expect(host.querySelector('[role="alert"]')!.textContent).toBe('Someone else changed this record. Reload to see their changes.');
      const reload = [...host.querySelectorAll<HTMLButtonElement>('button')].find(button => button.textContent === 'Reload')!;
      const reads = sent.filter(item => item.method === 'GET' && item.url.endsWith('/api/order/0000000000001')).length;
      reload.click();
      await flush(); await flush();
      expect(sent.filter(item => item.method === 'GET' && item.url.endsWith('/api/order/0000000000001')).length).toBe(reads + 1);
      expect(store.conflict.peek()).toBeNull();
      expect(host.querySelector('input')!.value).toBe('Other');
      expect(store.field('title').value.peek()).toBe('Other');
    });

    it('exposes the record of a field through a typed accessor', async () => {
      const { store } = backend();
      await store.open(id(1));
      expect(recordOf(store.field('title'))).toBe(store);
      expect(recordOf(localField({ name: 'x', type: 'text', label: 'X' }))).toBeNull();
    });
  });
});

describe("field order", () => {
  // Field, section and tab order: column flow in the DOM, the shared drag list (mouse, touch and
  // keyboard), Enter moving to the next field, and read-only values out of the Tab order.
  afterEach(() => { cleanup(); vi.restoreAllMocks(); });

  const order = (root: ParentNode) => [...root.querySelectorAll<HTMLElement>('[data-field]')].map(item => item.dataset.field);
  const node = (name: string) => html`<div class="ff" data-field=${name}><input aria-label=${name}></div>` as HTMLElement;

  describe('read-only values', () => {
    it('leave the Tab order but still take focus from a click', () => {
      const field = localField({ name: 'code', type: 'text', label: 'Code', read_only: true }, 'A-1');
      const calculated = localField({ name: 'total', type: 'decimal', label: 'Total', calculated: true }, '5');
      const host = render(() => FormSection({ title: 'Place', fields: [field, calculated] }));
      const values = [...host.querySelectorAll<HTMLElement>('.fval.ro')];
      expect(values).toHaveLength(2);
      expect(values.map(value => value.getAttribute('tabindex'))).toEqual(['-1', '-1']);
      expect([...host.querySelectorAll('.ff-hint')].every(hint => hint.getAttribute('tabindex') === '-1')).toBe(true);
      values[0].focus();
      expect(document.activeElement).toBe(values[0]);
    });
  });

  describe('Enter moves to the next field', () => {
    const press = (target: Element, init: KeyboardEventInit = {}) => {
      const event = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true, ...init });
      target.dispatchEvent(event);
      return event;
    };
    const form = (on: () => boolean) => {
      const fields = [localField({ name: 'first', type: 'text', label: 'First' }), localField({ name: 'note', type: 'longtext', label: 'Note' }),
        localField({ name: 'locked', type: 'text', label: 'Locked', read_only: true }), localField({ name: 'last', type: 'text', label: 'Last' })];
      const host = render(() => html`<div>${fields.map(field => fieldFor({ field }))}</div>`);
      enterMovesToNextField(host, on);
      const control = (name: string) => host.querySelector<HTMLElement>(`[data-field="${name}"] input, [data-field="${name}"] textarea`)!;
      return { host, control };
    };

    it('moves forward with Enter and back with Shift+Enter, skipping fields that cannot change', () => {
      const { control } = form(() => true);
      control('first').focus();
      expect(press(control('first')).defaultPrevented).toBe(true);
      expect(document.activeElement).toBe(control('note'));
      // Enter in long text is a new line.
      expect(press(control('note')).defaultPrevented).toBe(false);
      expect(document.activeElement).toBe(control('note'));
      control('last').focus();
      press(control('last'), { shiftKey: true });
      expect(document.activeElement).toBe(control('note'));
    });

    it('does nothing when the setting is off, or with Ctrl or Cmd (save)', () => {
      const on = cell(false);
      const { control } = form(() => on.get());
      control('first').focus();
      press(control('first'));
      expect(document.activeElement).toBe(control('first'));
      on.set(true);
      press(control('first'), { ctrlKey: true });
      expect(document.activeElement).toBe(control('first'));
      press(control('first'));
      expect(document.activeElement).toBe(control('note'));
    });
  });

  describe('dragList', () => {
    // Two lists of items, each with a grip button; moves are applied to the data and redrawn.
    function lists() {
      const data = cell<Record<string, string[]>>({ one: ['a', 'b', 'c'], two: ['d'] });
      const moves: Array<[string, string, string | null]> = [];
      const host = render(() => () => html`<div>${Object.entries(data.get()).map(([zone, items]) => html`<ul data-drop-zone="row" data-zone=${zone}>${items.map(id =>
        html`<li data-drag-item="row" data-drag-id=${id}><button type="button" data-drag-handle="row" aria-label=${`Move ${id}`}>⋮</button>${id}</li>`)}</ul>`)}</div>`);
      dragList(host, { kind: 'row', label: id => id.toUpperCase(), zoneLabel: zone => `list ${zone}`,
        move: (id, zone, before) => {
          moves.push([id, zone, before]);
          const next = Object.fromEntries(Object.entries(data.peek()).map(([key, items]) => [key, items.filter(item => item !== id)]));
          const target = next[zone], at = before ? target.indexOf(before) : -1;
          target.splice(at < 0 ? target.length : at, 0, id);
          data.set(next);
        } });
      const handle = (id: string) => host.querySelector<HTMLElement>(`[data-drag-id="${id}"] [data-drag-handle]`)!;
      const live = () => host.querySelector('[data-drag-live]')!.textContent;
      return { host, data, moves, handle, live };
    }
    const key = (target: Element, name: string) => target.dispatchEvent(new KeyboardEvent('keydown', { key: name, bubbles: true, cancelable: true }));

    it('keyboard: Space lifts, arrows move across lists, Space drops, with announcements', () => {
      const { data, handle, live, host } = lists();
      handle('b').focus();
      key(handle('b'), ' ');
      expect(live()).toContain('B lifted. B, position 2 of 3 in list one');
      expect(host.querySelector('[data-drag-id="b"]')!.classList.contains('drag-lifted')).toBe(true);
      key(handle('b'), 'ArrowDown');
      expect(data.peek().one).toEqual(['a', 'c', 'b']);
      expect(document.activeElement).toBe(handle('b'));
      key(handle('b'), 'ArrowDown');
      expect(data.peek()).toEqual({ one: ['a', 'c'], two: ['b', 'd'] });
      expect(live()).toBe('B, position 1 of 2 in list two');
      key(handle('b'), ' ');
      expect(live()).toContain('B dropped');
      expect(host.querySelector('.drag-lifted')).toBeNull();
    });

    it('keyboard: Escape puts the item back where it was lifted', () => {
      const { data, handle, live } = lists();
      handle('a').focus();
      key(handle('a'), 'Enter');
      key(handle('a'), 'ArrowDown');
      key(handle('a'), 'ArrowDown');
      expect(data.peek().one).toEqual(['b', 'c', 'a']);
      key(handle('a'), 'Escape');
      expect(data.peek().one).toEqual(['a', 'b', 'c']);
      expect(live()).toContain('Move cancelled');
      expect(document.activeElement).toBe(handle('a'));
    });

    const pointer = (type: string, target: Element, x: number, y: number, pointerType = 'mouse') =>
      target.dispatchEvent(new PointerEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y, pointerId: 1, pointerType, button: 0 }));
    /** Lay the items out in one column, 20px apart, so the pointer can aim at them. */
    const layout = (host: HTMLElement) => {
      const rows = [...host.querySelectorAll<HTMLElement>('[data-drag-item]')];
      rows.forEach((row, index) => { row.getBoundingClientRect = () => ({ top: index * 20, bottom: index * 20 + 20, left: 0, right: 200, width: 200, height: 20, x: 0, y: index * 20, toJSON() {} }) as DOMRect; });
      for (const zone of host.querySelectorAll<HTMLElement>('[data-drop-zone]')) zone.getBoundingClientRect = () => ({ top: 0, bottom: 100, left: 0, right: 200, width: 200, height: 100, x: 0, y: 0, toJSON() {} }) as DOMRect;
      (document as any).elementFromPoint = (_x: number, y: number) => rows[Math.floor(y / 20)] ?? null;
    };

    for (const pointerType of ['mouse', 'touch']) {
      it(`${pointerType}: press a grip, move and let go to drop before or after the item under the pointer`, () => {
        const { data, handle, host, moves } = lists();
        layout(host);
        pointer('pointerdown', handle('a'), 5, 5, pointerType);
        // A move under the threshold is still a click.
        pointer('pointermove', handle('a'), 6, 6, pointerType);
        expect(host.classList.contains('drag-active')).toBe(false);
        // Over the lower half of c (third row): after c.
        pointer('pointermove', handle('a'), 5, 55, pointerType);
        expect(host.querySelector('[data-drag-id="c"]')!.classList.contains('drag-over-after')).toBe(true);
        pointer('pointerup', handle('a'), 5, 55, pointerType);
        expect(moves.at(-1)).toEqual(['a', 'one', null]);
        expect(data.peek().one).toEqual(['b', 'c', 'a']);
        expect(host.querySelector('.drag-over-after, .drag-source')).toBeNull();
      });
    }

    it('a press without a move is a click, and a cancelled pointer moves nothing', () => {
      const { handle, host, moves } = lists();
      layout(host);
      pointer('pointerdown', handle('b'), 5, 25);
      pointer('pointerup', handle('b'), 5, 25);
      pointer('pointerdown', handle('b'), 5, 25);
      pointer('pointermove', handle('b'), 5, 65);
      pointer('pointercancel', handle('b'), 5, 65);
      expect(moves).toEqual([]);
    });
  });
});
