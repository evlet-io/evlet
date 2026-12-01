// The desk's lazily loaded screens (app/chunks.ts): a loading line until the chunk arrives, the screen at once
// once it has, and a note when it cannot load.
import { describe, expect, it } from 'vitest';
import { html, mount } from '../dom';
import { chunks, loadScreen, type Chunk } from '../app/chunks';

const settle = () => new Promise(resolve => setTimeout(resolve, 0));

function pending<T>() {
  let resolve!: (module: T) => void, reject!: (failure: unknown) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  const load: Chunk<T> = () => promise.then(module => load.loaded = module);
  return { load, resolve, reject };
}

describe('lazily loaded screens', () => {
  it('shows a loading line, then the screen', async () => {
    const chunk = pending<{ Screen: () => Node }>();
    const root = document.createElement('div');
    mount(root, () => loadScreen(chunk.load, ({ Screen }) => Screen()));
    expect(root.querySelector('[role="status"]')?.textContent).toBe('Loading…');
    chunk.resolve({ Screen: () => html`<div class="page">Reports</div>` as Node });
    await settle();
    expect(root.textContent).toBe('Reports');
  });

  it('opens a loaded screen at once', () => {
    const root = document.createElement('div');
    mount(root, () => loadScreen(chunks.docs, () => 'Docs'));
    expect(chunks.docs.loaded).toBeTruthy();
    expect(root.textContent).toBe('Docs');
  });

  it('says when the screen cannot load', async () => {
    const chunk = pending<object>();
    const root = document.createElement('div');
    mount(root, () => loadScreen(chunk.load, () => 'never'));
    chunk.reject(new TypeError('Failed to fetch dynamically imported module'));
    await settle();
    expect(root.querySelector('[role="alert"]')?.textContent).toBe('This page could not load. Reload and try again.');
  });

  it('stops when the page is left before the chunk arrives', async () => {
    const chunk = pending<object>();
    const root = document.createElement('div');
    let built = 0;
    const dispose = mount(root, () => loadScreen(chunk.load, () => { built++; return 'late'; }));
    dispose();
    chunk.resolve({});
    await settle();
    expect(built).toBe(0);
    expect(root.textContent).toBe('');
  });
});
