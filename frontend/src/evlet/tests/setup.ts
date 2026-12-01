// Browser APIs jsdom lacks, and a clean page after every test: files share one jsdom per worker.
import { afterEach, vi } from 'vitest';

Object.defineProperty(window, 'matchMedia', {
  value: vi.fn((query: string) => ({
    matches: false,
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  })),
  writable: true,
});
HTMLDialogElement.prototype.showModal = function () {
  this.open = true;
};
HTMLDialogElement.prototype.close = function () {
  this.open = false;
};
globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
Element.prototype.scrollIntoView = vi.fn();
// Load the lazy screens up front; chunks.test.ts covers loading on first use.
import { chunks } from '../app/chunks';
await Promise.all(Object.values(chunks).map(load => load()));

const startUrl = window.location.href;

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  document.head.querySelectorAll('[data-test-owned]').forEach(node => node.remove());
  document.body.replaceChildren();
  document.body.removeAttribute('class');
  document.body.removeAttribute('style');
  document.documentElement.removeAttribute('data-theme');
  try { localStorage.clear(); sessionStorage.clear(); } catch { /* storage unavailable */ }
  if (window.location.href !== startUrl) window.history.replaceState(null, '', startUrl);
});
