// Entry of the production app (index.html). Controls, the AI consent page and the screens in chunks.ts load as their own chunks.

import '../ui/styles.css';
// Rich text styles go before screens.css, which restyles .rt-view.
import '../richtext/richtext.css';
import './screens.css';
import { mount } from '../dom';
import { App } from './app';
import { AppClient } from './client';
import { readConfig } from './config';
import { appRouter } from './context';
import { startPwa } from './pwa';

startPwa();

const root = document.getElementById('evlet-app')!;
if (/^\/controls(\/|$)/.test(window.location.pathname)) {
  void import('../controls/app').then(({ Controls, controlsRouter }) => {
    const router = controlsRouter();
    router.start();
    mount(root, () => Controls({ router }));
  });
} else if (window.location.pathname === '/_/oauth/authorize') {
  void import('../settings/consent').then(({ ConsentPage }) => mount(root, () => ConsentPage({})));
} else if (readConfig().frontend === 'evlet.settings' && readConfig().realm === 'portal') {
  void import('./settings').then(({ PortalSettings }) => mount(root, () => PortalSettings(new AppClient({ api: readConfig().api }))));
} else {
  const config = readConfig();
  const router = appRouter({ base: config.base, docs: config.docs ?? undefined });
  router.start();
  mount(root, () => App({ router, api: new AppClient({ api: config.api }), dev: import.meta.env.DEV, libraryHref: '/evlet.html' }));
}
