// App pages (evlet.Page, docs/reference/ui-shell.md#app-pages): the desk draws an app's own page in its main area
// at /app/_page/<app>.<name>[/<item>], hands its script a frozen `page` object, and runs the cleanup on leaving.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { recorded, screen, start, stopAll, until, requests, text, type Route } from './screens-helpers';
import { copy, type Recorded } from './server';
import { setScriptImporter } from '../model/script';

const URL_ = '/assets/scripts/0123456789abcdef/pages/overview.js';

function schema(pages: unknown[]): Recorded {
  return { ...screen.schema, body: { ...copy(screen.schema.body), pages } };
}

const routes = (pages: unknown[]): Route[] => [
  ['GET', /\/api\/auth\/session$/, recorded.session],
  ['GET', /\/api\/schema$/, schema(pages)],
  ['GET', /\/api\/_services\/atlas\.overview\?/, { status: 200, etag: null, body: { projects: 3 } }],
];

const OVERVIEW = { key: 'atlas.overview', title: 'Overview', icon: null, url: URL_ };

describe('app pages', () => {
  afterEach(() => { vi.restoreAllMocks(); stopAll(); });

  it('draws the page with its item, calls services through the desk client and cleans up on leaving', async () => {
    const seen: any[] = [];
    const cleanup = vi.fn();
    setScriptImporter(async () => ({
      default(el: HTMLElement, page: any) {
        seen.push(page);
        page.title('Project board');
        page.api.service('atlas.overview', { year: 2026 }).then((data: any) => { el.textContent = `${page.item}: ${data.projects} projects`; });
        return cleanup;
      },
    }));
    const { host, router, sent } = start(routes([OVERVIEW]), '/app/_page/atlas.overview/P-7');
    await until(() => expect(text(host.querySelector('.ev-app-page[data-page="atlas.overview"]'))).toBe('P-7: 3 projects'));
    const page = seen[0];
    expect(Object.isFrozen(page) && Object.isFrozen(page.api) && Object.isFrozen(page.user)).toBe(true);
    expect(page.key).toBe('atlas.overview');
    expect(page.href('atlas.project', 'P 1')).toBe('/app/_page/atlas.project/P%201');
    expect(document.title).toBe('Project board');
    expect(requests(sent, 'GET', /\/api\/_services\/atlas\.overview\?year=2026$/)).toHaveLength(1);
    await expect(page.api.request('GET', '/auth/session')).rejects.toThrow('Page requests go to /api/ paths');
    void router.navigate('/docs');
    await until(() => expect(cleanup).toHaveBeenCalledTimes(1));
  });

  it('says so when the role cannot open the page, or its script has no default export', async () => {
    setScriptImporter(async () => ({}));
    const missing = start(routes([]), '/app/_page/atlas.overview');
    await until(() => expect(text(missing.host)).toContain('This page is not available'));
    stopAll();
    const broken = start(routes([OVERVIEW]), '/app/_page/atlas.overview');
    await until(() => expect(text(broken.host)).toContain('This page could not open'));
    expect(text(broken.host)).toContain('has no default export');
  });
});
