// The DOM layer: html templates and their safety rules, bindings, control flow (when, match, portal) and keyed each.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { batch, cell, describe as inspect, onCleanup, scope } from '../reactive';
import { each, html, match, mount, portal, safeUrl, template, when } from '../dom';

const disposers: Array<() => void> = [];
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); });
function render(view: () => Node) {
  const host = document.createElement('div');
  document.body.append(host);
  disposers.push(mount(host, view));
  return host;
}

/** Count DOM changes under a node, synchronously. */
function watch(target: Node) {
  const observer = new MutationObserver(() => {});
  observer.observe(target, { childList: true, subtree: true, characterData: true, attributes: true });
  return () => {
    const records = observer.takeRecords();
    observer.disconnect();
    return {
      added: records.reduce((sum, record) => sum + record.addedNodes.length, 0),
      removed: records.reduce((sum, record) => sum + record.removedNodes.length, 0),
      text: records.filter(record => record.type === 'characterData').length,
      attributes: records.filter(record => record.type === 'attributes').length,
    };
  };
}

describe('templates', () => {
  it('parses a call site once and clones it per use', () => {
    const spy = vi.spyOn(document, 'createElement');
    const make = (name: string) => html`<p class="greeting">Hello ${name}</p>`;
    const first = make('Ana') as HTMLElement, second = make('Omar') as HTMLElement;
    expect(spy.mock.calls.filter(([tag]) => tag === 'template')).toHaveLength(1);
    expect(first.outerHTML).toBe('<p class="greeting">Hello Ana</p>');
    expect(second.textContent).toBe('Hello Omar');
  });

  it('static template() clones a parsed fragment', () => {
    const row = template('<tr><td class="name"></td></tr>');
    const a = row() as HTMLElement, b = row() as HTMLElement;
    expect(a).not.toBe(b);
    expect(a.outerHTML).toBe('<tr><td class="name"></td></tr>');
  });

  it('never parses data as HTML', () => {
    const payload = '<img src=x onerror="alert(1)">';
    const node = html`<div title=${payload} data-x="${payload} tail">${payload}</div>` as HTMLElement;
    expect(node.querySelector('img')).toBeNull();
    expect(node.textContent).toBe(payload);
    expect(node.getAttribute('title')).toBe(payload);
    expect(node.getAttribute('data-x')).toBe(`${payload} tail`);
  });

  it('binds one effect per dynamic attribute, property, class, style and text', () => {
    const name = cell('Ana'), active = cell(false), width = cell('10px'), value = cell('a');
    const view = render(() => html`
      <section>
        <input prop:value=${value} aria-label="Name">
        <span class="badge ${() => (active.get() ? 'on' : 'off')}" class:active=${active} style:width=${width}>${name}</span>
      </section>`);
    const span = view.querySelector('span')!, input = view.querySelector('input')!;
    expect([span.className, input.value]).toEqual(['badge off', 'a']);
    const done = watch(view);
    name.set('Omar');
    expect(done()).toMatchObject({ added: 0, removed: 0, text: 1, attributes: 0 });
    active.set(true);
    width.set('20px');
    value.set('b');
    expect([span.className, span.style.width, input.value]).toEqual(['badge on active', '20px', 'b']);
  });

  it('keeps the written case of property names', () => {
    const node = html`<div prop:textContent=${'plain'}></div>` as HTMLElement;
    expect(node.textContent).toBe('plain');
    expect(node.attributes.length).toBe(0);
  });

  it('attaches events and removes them when the scope ends', () => {
    const clicks = vi.fn();
    const host = document.createElement('div');
    const dispose = mount(host, () => html`<button on:click=${clicks}>Save</button>`);
    const button = host.querySelector('button')!;
    button.click();
    dispose();
    button.click();
    expect(clicks).toHaveBeenCalledTimes(1);
  });

  it('supports several roots, static booleans and refs', () => {
    let seen: Element | null = null;
    const node = html`<label for="a">A</label><input id="a" disabled ref=${(el: Element) => { seen = el; }}>`;
    expect(node).toBeInstanceOf(DocumentFragment);
    const input = (node as DocumentFragment).querySelector('input')!;
    expect(input.disabled).toBe(true);
    expect(seen).toBe(input);
  });

  it('removes an attribute set to null', () => {
    const title = cell<string | null>('x');
    const view = render(() => html`<b title=${title}></b>`);
    title.set(null);
    expect(view.querySelector('b')!.hasAttribute('title')).toBe(false);
  });

  it('a reactive child switches between text, nodes, arrays and nothing', () => {
    const value = cell<unknown>('text');
    const div = render(() => html`<div>${() => value.get()}</div>`).querySelector('div')!;
    expect(div.textContent).toBe('text');
    value.set(html`<em>node</em>`);
    expect(div.querySelector('em')!.textContent).toBe('node');
    value.set(['a', 'b']);
    expect(div.textContent).toBe('ab');
    value.set(null);
    expect(div.textContent).toBe('');
  });

  it('an unquoted value before /> does not take the slash', () => {
    expect((html`<input value=${'v'}/>` as HTMLInputElement).getAttribute('value')).toBe('v');
  });

  it('refuses holes inside raw-text elements, but allows a textarea value binding and holes after them', () => {
    expect(() => html`<textarea>${'hello'}</textarea>`).toThrow('prop:value');
    expect(() => html`<title>${'t'}</title>`).toThrow('<title>');
    expect(() => html`<style>${'body{}'}</style>`).toThrow('<style>');
    expect(() => html`<script>${'1'}</script>`).toThrow('<script>');
    expect(() => html`<div><!-- ${'x'} --></div>`).toThrow();
    const root = render(() => html`<textarea prop:value=${'hello'}></textarea><p>${'after'}</p>`);
    expect(root.querySelector('textarea')!.value).toBe('hello');
    expect(root.querySelector('p')!.textContent).toBe('after');
  });
});

describe('URL and HTML sinks', () => {
  it.each([
    'javascript:alert(1)', ' JaVaScRiPt:alert(1)', 'data:text/html,<script>alert(1)</script>', 'vbscript:x',
    'java\tscript:alert(1)', 'java\nscript:alert(1)', '\x01javascript:alert(1)', '\u0000javascript:alert(1)', 'javascript\r:alert(1)',
  ])('href %j is refused', url => {
    expect((html`<a href=${url}>x</a>` as HTMLAnchorElement).getAttribute('href')).toBe('about:blank');
  });

  it.each(['https://evlet.io/x', 'http://a.b', 'mailto:a@b.ae', 'tel:+97141234567', '/m/invoice/1', 'record?id=2', '#lines', '//cdn.example/x.png'])
  ('href %j is allowed', url => {
    expect(safeUrl(url)).toBe(url);
  });

  it('checks prop: URL sinks and every URL-bearing attribute, whatever its case', () => {
    const root = render(() => html`
      <a prop:href=${'javascript:alert(1)'}>x</a><img prop:src=${'\x01javascript:1'}><form prop:action=${'javascript:1'}></form>
      <button FORMACTION=${'javascript:1'}>x</button>
      <svg><a xlink:href=${'javascript:alert(1)'}><text>x</text></a></svg>
      <video poster=${'javascript:1'}></video><object data=${'javascript:1'}></object>
      <a class="ping" ping=${'https://ok.example javascript:1'}>p</a>`);
    const attr = (selector: string, name: string) => root.querySelector(selector)!.getAttribute(name);
    expect([attr('a', 'href'), attr('img', 'src'), attr('form', 'action'), attr('button', 'formaction'), attr('svg a', 'xlink:href'),
      attr('video', 'poster'), attr('object', 'data')]).toEqual(Array(7).fill('about:blank'));
    expect(attr('.ping', 'ping')).toBe('https://ok.example');
  });

  it('keeps only safe srcset candidates', () => {
    const img = html`<img srcset=${'/a.png 1x, javascript:alert(1) 2x, https://c.example/b.png 3x'}>` as HTMLImageElement;
    expect(img.getAttribute('srcset')).toBe('/a.png 1x, https://c.example/b.png 3x');
  });

  it.each<[string, () => unknown, string | undefined]>([
    ['inline handlers', () => html`<a onclick=${'alert(1)'}>x</a>`, 'on:click'],
    ['innerHTML', () => html`<div prop:innerHTML=${'<b>x</b>'}></div>`, 'not allowed'],
    ['lower-case innerhtml', () => html`<a prop:innerhtml=${'<b>'}>x</a>`, 'not allowed'],
    ['srcdoc', () => html`<iframe srcdoc=${'<script>alert(1)</script>'}></iframe>`, 'srcdoc'],
    ['meta content', () => html`<meta http-equiv="refresh" content=${'0;url=javascript:alert(1)'}>`, 'meta'],
    ['SVG animate values', () => html`<svg><animate attributeName="href" values=${'javascript:alert(1)'}/></svg>`, 'animate'],
    ['SVG set to', () => html`<svg><set attributeName="href" to=${'javascript:1'}/></svg>`, 'set'],
    ['style text', () => html`<div style=${'position:fixed'}>x</div>`, 'style:'],
    ['style text in a quoted attribute', () => html`<div style="color: ${'red'}">x</div>`, 'style:'],
    ['attribute names from holes', () => html`<a ${'onclick'}="x">x</a>`, undefined],
    ['tag names from holes', () => html`<${'script'}>x</a>`, undefined],
  ])('refuses %s from values', (_name, build, message) => {
    expect(build).toThrow(message);
  });
});

describe('control flow', () => {
  it('when switches only on a truthiness change and disposes the old branch', () => {
    const count = cell(1);
    const created = vi.fn();
    const view = render(() => html`<div>${when(() => count.get() > 0, () => { created(); return html`<b>${count}</b>`; }, () => 'none')}</div>`);
    count.set(2);
    expect(view.textContent).toBe('2');
    expect(created).toHaveBeenCalledTimes(1);
    count.set(0);
    expect(view.textContent).toBe('none');
    expect(inspect(count).observers).toHaveLength(1); // only the condition still reads count
  });

  it('match renders the case for a value, falls back, and leaves no orphans over many switches', () => {
    const stage = cell<'draft' | 'issued' | 'void'>('draft');
    const p = render(() => html`<p>${match(stage, { draft: () => 'Draft', issued: () => html`<strong>Issued</strong>` }, () => 'Other')}</p>`).querySelector('p')!;
    expect(p.textContent).toBe('Draft');
    stage.set('issued');
    expect(p.querySelector('strong')).not.toBeNull();
    stage.set('void');
    expect(p.textContent).toBe('Other');
    for (let index = 0; index < 301; index++) stage.set((['draft', 'issued', 'void'] as const)[index % 3]);
    expect(p.textContent).toBe('Draft');
    expect([...p.childNodes].filter(node => node.nodeType !== Node.COMMENT_NODE)).toHaveLength(1);
  });

  it('portal renders elsewhere and removes all its content with the scope, also when it grew', () => {
    const target = document.createElement('div');
    const open = cell(true), lines = cell(['a']);
    render(() => html`<main>${when(open, () => portal(target, () => html`<dialog open>${() => lines.get().map(line => html`<p>${line}</p>`)}</dialog>`))}</main>`);
    expect(target.querySelector('dialog')).not.toBeNull();
    lines.set(['a', 'b']);
    open.set(false);
    expect(target.childNodes).toHaveLength(0);
  });

  it('switching an outer when removes content an inner when added later', () => {
    const a = cell(true), b = cell(false);
    const root = render(() => html`<div>${when(a, () => when(b, () => html`<p>inner</p>`), () => 'off')}</div>`);
    b.set(true);
    expect(root.textContent).toBe('inner');
    a.set(false);
    expect(root.textContent).toBe('off');
    expect(root.querySelector('p')).toBeNull();
  });

  it('a branch whose child lists grew is removed entirely', () => {
    const a = cell(true), items = cell(['x']);
    const root = render(() => html`<div>${when(a, () => html`<b>${() => items.get().map(s => html`<i>${s}</i>`)}</b>${() => items.get().map(s => html`<i>${s}</i>`)}`)}</div>`);
    items.set(['x', 'y', 'z']);
    expect(root.querySelectorAll('i')).toHaveLength(6);
    a.set(false);
    expect(root.querySelectorAll('i')).toHaveLength(0);
  });

  it('a dynamic child that switches away from a region keeps no orphans', () => {
    const show = cell(true), mode = cell<'region' | 'text'>('region');
    const root = render(() => html`<div>${() => mode.get() === 'region' ? when(show, () => html`<em>yes</em>`) : 'plain'}</div>`);
    show.set(false);
    show.set(true);
    mode.set('text');
    expect(root.textContent).toBe('plain');
    expect(root.querySelector('em')).toBeNull();
  });
});

describe('keyed each', () => {
  type Item = { id: string; label: string };
  const items = (...ids: string[]) => ids.map(id => ({ id, label: id.toUpperCase() }));
  function list(source: ReturnType<typeof cell<Item[]>>) {
    const made = vi.fn();
    const view = render(() => html`<ul>${each(source, item => item.id, item => { made(); return html`<li>${() => item().label}</li>`; })}</ul>`);
    return { ul: view.querySelector('ul')!, made };
  }
  const labels = (ul: Element) => [...ul.querySelectorAll('li')].map(li => li.textContent);

  it('creates each row once, reuses it by key and updates it in place', () => {
    const source = cell(items('a', 'b'));
    const { ul, made } = list(source);
    const before = [...ul.children];
    source.set(items('a', 'b'));
    expect([...ul.children]).toEqual(before);
    const done = watch(ul);
    source.set([{ id: 'a', label: 'Changed' }, { id: 'b', label: 'B' }]);
    expect(done()).toMatchObject({ added: 0, removed: 0, text: 1 });
    expect(labels(ul)).toEqual(['Changed', 'B']);
    expect(made).toHaveBeenCalledTimes(2);
  });

  it.each([
    ['swapping two neighbours', ['a', 'c', 'b', 'd', 'e'], 1],
    ['moving the last row to the front', ['e', 'a', 'b', 'c', 'd'], 1],
    ['reversing four of five rows', ['d', 'c', 'b', 'a', 'e'], 3],
  ])('%s moves the fewest rows', (_name, order, moves) => {
    const source = cell(items('a', 'b', 'c', 'd', 'e'));
    const { ul } = list(source);
    const done = watch(ul);
    source.set(items(...order));
    expect(labels(ul)).toEqual(order.map(id => id.toUpperCase()));
    expect(done().added).toBe(moves);
  });

  it('inserts and removes only the changed rows', () => {
    const source = cell(items('a', 'b', 'c'));
    const { ul, made } = list(source);
    const done = watch(ul);
    source.set(items('a', 'x', 'c', 'y'));
    expect(labels(ul)).toEqual(['A', 'X', 'C', 'Y']);
    expect(done()).toMatchObject({ added: 2, removed: 1 });
    expect(made).toHaveBeenCalledTimes(5);
  });

  it('runs a removed row cleanups and stops its bindings', () => {
    const label = cell('shared');
    const source = cell(['a', 'b']);
    const cleaned: string[] = [];
    render(() => html`<ul>${each(source, id => id, item => { const id = item(); onCleanup(() => cleaned.push(id)); return html`<li>${label}</li>`; })}</ul>`);
    expect(inspect(label).observers).toHaveLength(2);
    source.set(['a']);
    expect(inspect(label).observers).toHaveLength(1);
    expect(cleaned).toEqual(['b']);
  });

  it('shows a fallback while empty', () => {
    const source = cell<Item[]>([]);
    const view = render(() => html`<ul>${each(source, item => item.id, item => html`<li>${() => item().label}</li>`, { fallback: () => html`<li class="empty">No lines yet</li>` })}</ul>`);
    expect(view.querySelector('.empty')).not.toBeNull();
    source.set(items('a'));
    expect(view.querySelector('.empty')).toBeNull();
    source.set([]);
    expect(view.querySelector('.empty')).not.toBeNull();
  });

  it('moves rows that render several nodes, a when() or an accessor as a unit', () => {
    const pairs = cell(['a', 'b']), open = cell(false), named = cell([{ id: 1, name: 'x' }]);
    const view = render(() => html`
      <div class="pairs">${each(pairs, id => id, item => html`<dt>${item}</dt><dd>${() => item() + '!'}</dd>`)}</div>
      <div class="whens">${each(pairs, x => x, x => when(open, () => html`<span>${x()}</span>`))}</div>
      <div class="names">${each(named, x => x.id, x => () => x().name)}</div>`);
    const part = (name: string) => view.querySelector(`.${name}`)!.textContent;
    open.set(true);
    pairs.set(['b', 'a']);
    named.set([{ id: 1, name: 'y' }]);
    expect([part('pairs'), part('whens'), part('names')]).toEqual(['bb!aa!', 'ba', 'y']);
    pairs.set([]);
    expect(view.querySelectorAll('span')).toHaveLength(0);
    pairs.set(['b', 'a']);
    expect(part('whens')).toBe('ba');
  });

  it('gives rows a reactive index', () => {
    const source = cell(['a', 'b', 'c']);
    const view = render(() => html`<ol>${each(source, id => id, (item, index) => html`<li>${() => index() + 1}. ${item}</li>`)}</ol>`);
    source.set(['c', 'a', 'b']);
    expect([...view.querySelectorAll('li')].map(li => li.textContent)).toEqual(['1. c', '2. a', '3. b']);
  });

  it('a duplicate key is reported, disposes the rows made in that pass and keeps the DOM as it was', () => {
    const list = cell([1, 2]), label = cell('L');
    const errors: unknown[] = [];
    const root = document.createElement('div');
    disposers.push(scope(() => { mount(root, () => html`<ul>${each(list, x => x, x => html`<li>${label}${x()}</li>`)}</ul>`); }, { onError: error => errors.push(error) }));
    list.set([3, 4, 3]);
    expect(errors).toHaveLength(1);
    expect(errors[0]).toBeInstanceOf(Error);
    expect([...root.querySelectorAll('li')].map(li => li.textContent)).toEqual(['L1', 'L2']);
    expect(inspect(label).observers).toHaveLength(2);
    list.set([3, 1]);
    expect([...root.querySelectorAll('li')].map(li => li.textContent)).toEqual(['L3', 'L1']);
  });

  it('matches a reference over random edits and reuses nodes', () => {
    let seed = 7;
    const random = () => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed / 0x7fffffff; };
    const list = cell<number[]>([]);
    const ul = render(() => html`<ul>${each(list, x => x, x => html`<li>${() => x()}</li>`)}</ul>`).querySelector('ul')!;
    const nodes = new Map<number, Node>();
    let next = 1;
    for (let step = 0; step < 300; step++) {
      let items = list.peek().slice();
      const op = random();
      if (op < 0.3) items.splice(Math.floor(random() * (items.length + 1)), 0, next++);
      else if (op < 0.5 && items.length) items.splice(Math.floor(random() * items.length), 1);
      else if (op < 0.7) for (let i = items.length - 1; i > 0; i--) { const j = Math.floor(random() * (i + 1)); [items[i], items[j]] = [items[j], items[i]]; }
      else if (op < 0.8) items = [];
      else for (let k = Math.floor(random() * 5); k > 0; k--) items.push(next++);
      list.set(items);
      const rendered = [...ul.querySelectorAll('li')];
      expect(rendered.map(li => Number(li.textContent))).toEqual(items);
      for (const li of rendered) {
        const key = Number(li.textContent);
        if (nodes.has(key)) expect(nodes.get(key)).toBe(li);
        nodes.set(key, li);
      }
    }
  });

  it('a 1,000-row list edit touches only the bound text nodes', () => {
    const rows = Array.from({ length: 1000 }, (_, index) => ({ id: index, qty: cell(String(index)) }));
    const total = cell(0);
    const view = render(() => html`<table><tbody>${each(rows, row => row.id, row => html`<tr><td>${row().qty}</td></tr>`)}</tbody><tfoot><tr><td>${total}</td></tr></tfoot></table>`);
    expect(view.querySelectorAll('tbody tr')).toHaveLength(1000);
    const done = watch(view);
    batch(() => { rows[500].qty.set('x'); total.set(1); });
    expect(done()).toMatchObject({ added: 0, removed: 0, text: 2, attributes: 0 });
  });
});
