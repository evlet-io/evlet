// Browser APIs jsdom does not provide, for every test file.
import { vi } from 'vitest';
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
// The desk's lazily loaded screens (app/chunks.ts), loaded up front so they open at once as in a browser after
// prefetch; tests/chunks.test.ts covers loading them on first use.
import { chunks } from '../app/chunks';
await Promise.all(Object.values(chunks).map(load => load()));
