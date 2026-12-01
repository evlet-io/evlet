// Docs: the developer guide (in development), Help for people who use the app, topic addresses, and the State
// display topic, whose live examples are the record page's own State pieces over sample schemas.
import { afterEach, describe, expect, it } from 'vitest';
import { adminRoutes, byText, click, lastToast, start, stopAll, text, until } from './screens-helpers';
import { mountApp, sharedApp, type Mounted } from './app-helpers';

const mounted: Mounted[] = [];
afterEach(() => { stopAll(); mounted.splice(0).forEach(app => app.stop()); });

describe('the developer guide', () => {
  it('opens a deep link to a topic, with the topic in the breadcrumb, and moves between topics', async () => {
    const { host } = start(adminRoutes(), '/docs/screens');
    await until(() => expect(text(host.querySelector('.ph h1'))).toBe('Screens and routes'));
    expect(host.querySelector('.crumbs a')!.getAttribute('href')).toBe('/docs');
    expect(text(host.querySelector('.crumbs .cur'))).toBe('Screens and routes');
    click(byText(host, '.ev-docs .tabs a', 'Troubleshooting'));
    await until(() => expect(location.pathname).toBe('/docs/troubleshooting'));
    expect(text(host.querySelector('.ph h1'))).toBe('Troubleshooting');
    expect(byText(host, 'h2', 'A record changed before I saved')).not.toBeNull();
  });

  it('keeps Getting started in step with the README and lists the Help topics too', async () => {
    const { host } = start(adminRoutes(), '/docs/getting-started');
    await until(() => expect(text(host.querySelector('.ph h1'))).toBe('Getting started'));
    expect(host.querySelector('.ev-docs')!.getAttribute('data-docs')).toBe('developer');
    const shown = text(host.querySelector('.ev-doc-article'));
    expect(shown).toContain('pip install --upgrade evlet');
    expect(shown).toContain('evlet setup myproject --app notes --instance acme --dev');
    expect(shown).not.toMatch(/whl|uvicorn/);
    const tabs = [...host.querySelectorAll('.ev-docs .tabs a')].map(text);
    expect(tabs[0]).toBe('Build with Evlet');
    expect(tabs).toContain('Keyboard shortcuts');
  });

  it('lists every root model the role can read in the aside, without Table rows', async () => {
    const { host } = start(adminRoutes(), '/docs');
    await until(() => expect(host.querySelectorAll('.ev-doc-aside li a').length).toBeGreaterThan(0));
    const links = [...host.querySelectorAll<HTMLAnchorElement>('.ev-doc-aside li a')].map(link => [text(link), link.getAttribute('href')]);
    expect(links).toEqual([['Customers', '/app/customer'], ['Products', '/app/product'], ['Orders', '/app/order'], ['Contacts', '/app/contact'], ['Quotes', '/app/quote']]);
  });
});

describe('Help, outside development', () => {
  it('shows people who use the app Help, not the developer guide', async () => {
    const app = mountApp(adminRoutes(), '/docs', { dev: false });
    mounted.push(app);
    await until(() => expect(text(app.host.querySelector('.ph h1'))).toBe('Help'));
    expect(app.host.querySelector('.ev-docs')!.getAttribute('data-docs')).toBe('help');
    expect([...app.host.querySelectorAll('.ev-docs .tabs a')].map(text)).toEqual(['Help', 'Working with records', 'Keyboard shortcuts']);
    expect(app.host.querySelector('.ev-code')).toBeNull();
    expect(app.host.querySelectorAll('.ev-help-models li').length).toBeGreaterThan(0);
  });

  it('sends a developer topic address to Help', async () => {
    const app = mountApp(adminRoutes(), '/docs/getting-started', { dev: false });
    mounted.push(app);
    await until(() => expect(text(app.host.querySelector('.ph h1'))).toBe('Help'));
  });
});

describe('Docs, State display', () => {
  it('is linked from the overview', async () => {
    const { host } = start(adminRoutes(), '/docs');
    await until(() => expect(byText(host, '.ev-doc-link', /^State display/)).not.toBeNull());
    click(byText(host, '.ev-doc-link', /^State display/));
    await until(() => expect(location.pathname).toBe('/docs/states'));
  });

  describe('its examples', () => {
    // Each test reads or moves its own example, so one page serves them all.
    const app = sharedApp(adminRoutes, '/docs/states', host => expect(text(host.querySelector('.ph h1'))).toBe('State display'));
    const example = (name: string) => app.host.querySelector<HTMLElement>(`[data-example="${name}"]`)!;
    const mainLabel = (root: Element) => text(root.querySelector('.split-main'));

    it('shows every example next to its Python', () => {
      expect(text(byText(app.host, '.ev-docs .tabs a', 'State display'))).toBe('State display');
      for (const name of ['badge', 'bar', 'none', 'colours', 'locked', 'version', 'approval', 'primary', 'dialog']) expect(example(name), name).not.toBeNull();
      const python = [...app.host.querySelectorAll('.ev-code pre')].map(node => text(node));
      for (const code of ['show="badge"', 'show="bar"', 'show="none"', 'levels=(Level(by=("manager",)']) expect(python.some(item => item.includes(code)), code).toBe(true);
    });

    it('show="badge": the coloured badge offers the moves and moves the example', async () => {
      const badge = example('badge').querySelector<HTMLButtonElement>('.ev-status-go')!;
      expect(badge.className).toContain('b-blue');
      expect(badge.getAttribute('aria-label')).toBe('Status: Qualified. Change status');
      expect(mainLabel(example('badge'))).toBe('Send proposal');
      click(badge);
      await until(() => expect(byText(document, '[role="menuitem"]', 'Send proposal')).not.toBeNull());
      expect(byText(document, '[role="menuitem"]', 'Mark lost')).not.toBeNull();
      click(byText(document, '[role="menuitem"]', 'Send proposal'));
      await until(() => expect(text(example('badge').querySelector('.ev-status'))).toBe('Proposal'));
      expect(example('badge').querySelector('.ev-status')!.className).toContain('b-violet');
    });

    it('show="bar": every step, the current marked, final steps green and rose, only allowed moves are buttons', async () => {
      const bar = example('bar').querySelector('.stepper')!;
      expect(bar.getAttribute('aria-label')).toBe('Deal status');
      const steps = [...bar.querySelectorAll('.step')];
      expect(steps.map(step => text(step))).toEqual(['Lead', 'Qualified', 'Proposal', 'Negotiation', 'Won', 'Lost']);
      expect(bar.querySelector('[aria-current="step"]')!.textContent).toContain('Proposal');
      expect(steps.filter(step => step.classList.contains('done')).length).toBe(2);
      expect(steps[4].classList.contains('won')).toBe(true);
      expect(steps[5].classList.contains('lost')).toBe(true);
      expect([...bar.querySelectorAll('.step-go')].map(button => text(button))).toEqual(['Negotiation', 'Lost']);
      click(bar.querySelector('.step-go'));
      await until(() => expect(example('bar').querySelector('[aria-current="step"]')!.textContent).toContain('Negotiation'));
    });

    it('show="none": no badge, and the header keeps its moves', () => {
      expect(example('none').querySelector('.ev-status')).toBeNull();
      expect(mainLabel(example('none'))).toBe('Send proposal');
    });

    it('colours the steps, draws the draft pill, and locks or cancels final steps', () => {
      const looks = [...example('colours').querySelectorAll('.ev-status')].map(node => [text(node), node.className]);
      expect(looks.map(([label]) => label)).toEqual(['Lead', 'Qualified', 'Proposal', 'Negotiation', 'Won', 'Lost', 'Draft', 'Issued', 'Paid', 'Void']);
      const cls = (label: string) => looks.find(([name]) => name === label)![1];
      expect(cls('Lead')).toContain('ev-status-draft');
      expect(cls('Qualified')).toContain('b-blue');
      expect(cls('Negotiation')).toContain('b-amber');
      // A locked or final step with a colour keeps its coloured pill, with a lock instead of the dot.
      expect(cls('Won')).toContain('ev-status-lockpill');
      expect(cls('Won')).toContain('b-green');
      expect(cls('Lost')).toContain('ev-status-cancelled');
      expect(cls('Issued')).toContain('ev-status-lockpill');
      expect(cls('Void')).toContain('ev-status-cancelled');
    });

    it('shows locked and released steps, and the version marker', () => {
      expect([...example('locked').querySelectorAll('.inv-banner')].map(node => text(node))).toEqual([
        'Draft. Everything can change until it is issued.', 'Issued and locked. Only remarks can change.',
        'Void on 13-11-2026 by Sam Lee. Reason: Sent twice. Only remarks can change.']);
      const markers = [...example('version').querySelectorAll('[aria-label^="Version"]')];
      expect(markers.map(node => node.getAttribute('aria-label'))).toEqual(['Version: v2 released', 'Version: v2, changed since', 'Version: Not released yet']);
      expect(markers.map(node => node.className)).toEqual(['pill ev-status b-green', 'pill ev-status b-amber', 'pill ev-status b-slate']);
    });

    it('shows a step waiting for approval: its level, and Approve blocked for the submitter', () => {
      const rows = [...example('approval').querySelectorAll('.ev-doc-example-row')];
      expect(rows.map(row => row.querySelector('[aria-label^="Approval"]')!.getAttribute('aria-label'))).toEqual(['Approval: Pending manager approval · level 1', 'Approval: Pending manager approval · level 1']);
      const [manager, submitter] = rows.map(row => row.querySelector('.split-main')!);
      expect(text(manager)).toBe('Approve');
      expect(manager.hasAttribute('data-blocked')).toBe(false);
      expect(text(submitter)).toBe('Approve');
      expect(submitter.getAttribute('aria-disabled')).toBe('true');
      click(submitter);
      expect(lastToast()).toBe('Waiting for another approver');
    });

    it('puts the primary move before the others, and shows a blocked move with its reason', async () => {
      const rows = [...example('primary').querySelectorAll('.ev-doc-example-row')];
      expect(rows.map(row => mainLabel(row))).toEqual(['Mark won', 'Revise proposal', 'Mark won']);
      expect(rows[2].querySelector('.split-main')!.hasAttribute('data-blocked')).toBe(true);
      expect(text(rows[2])).toContain('The condition for this move is not met');
      click(rows[0].querySelector('.split-more'));
      await until(() => expect([...document.querySelectorAll('[role="menuitem"]')].map(node => text(node))).toEqual(['Revise proposal', 'Mark lost']));
    });

    it('asks the move dialog for a required remark and the asked field', async () => {
      click(byText(example('dialog'), 'button', 'Try Mark lost'));
      await until(() => expect(document.querySelector('[role="dialog"]')).not.toBeNull());
      const dialog = document.querySelector('[role="dialog"]')!;
      expect(text(dialog)).toContain('Why was it lost?');
      expect(text(dialog)).toContain('Competitor');
      click(byText(dialog, '.modal-f button', 'Mark lost'));
      await until(() => expect(text(dialog)).toContain('Why was it lost? is required'));
    });
  });
});
