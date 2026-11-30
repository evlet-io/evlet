// Settings: the personal and app settings pages, region, two-step sign-in, and the dates the region sets.
import { afterEach, describe, expect, it } from 'vitest';
import { adminRoutes, byText, click, lastToast, press, recorded, requests, screen, start, stopAll, text, typeInto, until, type Route } from './screens-helpers';
import { choiceValues, choose, cleanup, render } from './ui-helpers';
import { copy } from './server';
import { setRegion, todayDate, todayGst, todayIn } from '../model/format';
import { Calendar, rangePresets } from '../ui/pickers';

describe('settings', () => {
  afterEach(() => { stopAll(); setRegion({}); document.documentElement.removeAttribute('dir'); });

  const me = (change: (body: any) => void = () => {}) => { const value = copy(screen.settings_me); change(value.body); return value; };
  const routes = (extra: Route[] = [], settings = me()): Route[] => [...adminRoutes(), ['GET', /\/api\/_settings\/me$/, settings],
    ['PATCH', /\/api\/_settings\/me\/prefs$/, screen.settings_prefs], ...extra];

  describe('the account area', () => {
    it('opens a menu in the design order, with Controls only for roles that open it', async () => {
      const { host } = start(routes(), '/docs');
      await until(() => expect(text(host.querySelector('.me .n'))).toBe('Owner'));
      expect(text(host.querySelector('.me .e'))).toBe('Managing Director');
      click(host.querySelector('.me'));
      expect(text(document.querySelector('.me-head strong'))).toBe('Owner Admin');
      // The name block is styled apart from the avatar, so the avatar keeps its centred letter.
      expect(document.querySelector('.me-head .me-who strong')).not.toBeNull();
      expect(document.querySelector('.me-head .me-who .avatar')).toBeNull();
      expect([...document.querySelectorAll('.pop [role="menuitem"]')].map(text)).toEqual(['Your profile', 'Appearance', 'Sign-in & security', 'Change password', 'Dark theme', 'All settings', 'Controls↗', 'Sign out']);
      click(byText(document.body, '.pop [role="menuitem"]', 'All settings'));
      await until(() => expect(location.pathname).toBe('/settings/profile'));
      stopAll();
      const viewer = start(routes([], me(body => { body.controls = false; })), '/docs');
      await until(() => expect(viewer.host.querySelector('.me')).not.toBeNull());
      click(viewer.host.querySelector('.me'));
      expect([...document.querySelectorAll('.pop [role="menuitem"]')].map(text)).not.toContain('Controls↗');
    });
  });

  describe('change password from the account menu', () => {
    const PASSWORD = /\/api\/_settings\/me\/password$/;
    const openDialog = async (extra: Route[] = [], settings = me()) => {
      const started = start(routes(extra, settings), '/docs');
      await until(() => expect(started.host.querySelector('.me')).not.toBeNull());
      await until(() => expect(text(started.host.querySelector('.me .n'))).toBe('Owner'));
      click(started.host.querySelector('.me'));
      click(byText(document.body, '.pop [role="menuitem"]', 'Change password'));
      await until(() => expect(text(document.querySelector('.modal h2'))).toBe('Change password'));
      return started;
    };
    const fill = (current: string, next: string, again: string) => {
      typeInto(document.querySelector<HTMLInputElement>('.modal #pw-cur')!, current);
      typeInto(document.querySelector<HTMLInputElement>('.modal #pw-new')!, next);
      typeInto(document.querySelector<HTMLInputElement>('.modal #pw-again')!, again);
    };
    const send = () => click(byText(document.body, '.modal-f button', 'Change password'));

    it('opens a dialog with labelled fields, the workspace rule and focus on the first field; Esc closes it', async () => {
      await openDialog();
      const inputs = [...document.querySelectorAll<HTMLInputElement>('.modal input')];
      expect(inputs.map(input => [input.id, input.type, input.autocomplete])).toEqual([
        ['pw-cur', 'password', 'current-password'], ['pw-new', 'password', 'new-password'], ['pw-again', 'password', 'new-password']]);
      for (const input of inputs) expect(document.querySelector(`.modal label[for="${input.id}"]`)).not.toBeNull();
      expect(document.activeElement?.id).toBe('pw-cur');
      expect(text(document.querySelector('.modal #pw-rules'))).toBe('At least 15 characters.');
      press(document.activeElement!, 'Escape');
      expect(document.querySelector('.modal')).toBeNull();
    });

    it('is hidden where Settings has no password change', async () => {
      const { host } = start(routes([], me(body => { body.pages = ['profile', 'appearance', 'notifications']; })), '/docs');
      await until(() => expect(text(host.querySelector('.me .n'))).toBe('Owner'));
      click(host.querySelector('.me'));
      expect([...document.querySelectorAll('.pop [role="menuitem"]')].map(text)).not.toContain('Change password');
    });

    it('checks a short password and a mismatch before sending anything', async () => {
      const { sent } = await openDialog();
      fill('fake current value', 'short', 'short');
      send();
      expect(text(document.querySelector('.modal #pw-new-err'))).toBe('Your workspace needs at least 15 characters.');
      expect(document.querySelector('.modal #pw-new-err')!.getAttribute('role')).toBe('alert');
      expect(document.querySelector('.modal #pw-new')!.getAttribute('aria-invalid')).toBe('true');
      fill('fake current value', 'a fake new long value', 'a different fake value');
      send();
      expect(text(document.querySelector('.modal #pw-again-err'))).toBe("The two new passwords don't match.");
      expect(requests(sent, 'POST', /password$/)).toHaveLength(0);
    });

    it('shows the server error under the field it names, and a general one as from the server', async () => {
      let reply: any = { status: 422, etag: null, body: { error: 'Validation failed', fields: { current: 'That password is not right.' } } };
      const { sent } = await openDialog([['POST', PASSWORD, () => reply]]);
      fill('a wrong fake value', 'a fake new long value', 'a fake new long value');
      send();
      await until(() => expect(text(document.querySelector('.modal #pw-cur-err'))).toBe('That password is not right.'));
      expect(document.querySelector('.modal')).not.toBeNull();
      reply = { status: 409, etag: null, body: { error: 'Your password changed meanwhile. Reload the page.' } };
      send();
      await until(() => expect(text(document.querySelector('.modal [role="alert"]'))).toBe('The server said: Your password changed meanwhile. Reload the page.'));
      expect(requests(sent, 'POST', /password$/)).toHaveLength(2);
    });

    it('sends the change, closes and says other devices were signed out', async () => {
      const { sent } = await openDialog([['POST', PASSWORD, { status: 200, etag: null, body: { changed: true, revoked_keys: 0 } }]]);
      fill('fake current value', 'a fake new long value', 'a fake new long value');
      send();
      await until(() => expect(document.querySelector('.modal')).toBeNull());
      expect(requests(sent, 'POST', /password$/)[0].body).toEqual({ current: 'fake current value', new: 'a fake new long value' });
      expect(lastToast()).toBe('Password changed. Other devices were signed out.');
    });
  });

  describe('personal pages', () => {
    it('shows the System Administrator a fixed profile and saves its email at once with its password, also on a served instance', async () => {
      const { host, sent } = start(routes([
        ['POST', /\/api\/_settings\/me\/email$/, sent => ({ status: 200, etag: null, body: { email: sent.body.email } })],
      ], me(body => { body.builtin = true; body.development = false; body.profile = { ...body.profile, full_name: 'System Administrator', email: '' }; })), '/settings/profile');
      await until(() => expect(text(host.querySelector('.set-head h1'))).toBe('Profile'));
      // Name, title and photo can't change; there is no upload or name field to type in.
      expect(host.querySelector('#pf-full_name')).toBeNull();
      expect(host.querySelector('#photo-in')).toBeNull();
      expect(host.querySelector<HTMLInputElement>('input[aria-label="Full name"]')!.disabled).toBe(true);
      click(byText(host, 'button', 'Add'));
      await until(() => expect(document.querySelector('#ae-email')).toBeTruthy());
      typeInto(document.querySelector<HTMLInputElement>('#ae-email')!, 'ops@example.test');
      click(byText(document.body, '.modal button', 'Save email'));
      expect(text(document.querySelector('.modal .err'))).toBe('Enter your current password.');
      typeInto(document.querySelector<HTMLInputElement>('#ae-password')!, 'my password');
      click(byText(document.body, '.modal button', 'Save email'));
      await until(() => expect(document.querySelector('.modal')).toBeNull());
      expect(requests(sent, 'POST', /email$/)[0].body).toEqual({ email: 'ops@example.test', password: 'my password' });
      expect(lastToast()).toBe('Notifications now go to ops@example.test');
      await until(() => expect(host.querySelector<HTMLInputElement>('input[aria-label="Email"]')!.value).toBe('ops@example.test'));
    });

    it('saves the profile as you go and asks for a confirmation link to change the email', async () => {
      const { host, sent } = start(routes([
        ['PATCH', /\/api\/_settings\/me\/profile$/, sent => ({ status: 200, etag: null, body: { ...screen.settings_me.body.profile, ...sent.body } })],
        ['POST', /\/api\/_settings\/me\/email$/, { status: 200, etag: null, body: { sent: 'new@example.com', link: 'http://127.0.0.1:8000/settings/profile?confirm=abc' } }],
      ]), '/settings/profile');
      await until(() => expect(text(host.querySelector('.set-head h1'))).toBe('Profile'));
      expect(text(host.querySelector('.crumbs .cur'))).toBe('Profile');
      // The history button sits on the right of the top bar, directly left of the notification bell.
      await until(() => expect(host.querySelector('.top-actions .inbox-btn')).not.toBeNull());
      expect(host.querySelector('.top-actions .inbox-btn')!.previousElementSibling!.classList.contains('rec-btn')).toBe(true);
      typeInto(host.querySelector<HTMLInputElement>('#pf-title')!, 'Director');
      await until(() => expect(requests(sent, 'PATCH', /profile$/)[0]?.body).toEqual({ title: 'Director' }));
      await until(() => expect(text(host.querySelector('.me .e'))).toBe('Director'));
      click(byText(host, 'button', 'Change'));
      typeInto(document.querySelector<HTMLInputElement>('#ce')!, 'not an email');
      click(byText(document.body, '.modal button', 'Send link'));
      expect(text(document.querySelector('.modal .err'))).toBe('Enter a valid email address.');
      typeInto(document.querySelector<HTMLInputElement>('#ce')!, 'new@example.com');
      click(byText(document.body, '.modal button', 'Send link'));
      expect(text(document.querySelector('.modal .err'))).toBe('Enter your password.');
      typeInto(document.querySelector<HTMLInputElement>('#ra-password')!, 'my password');
      click(byText(document.body, '.modal button', 'Send link'));
      await until(() => expect(text(document.querySelector('.modal h2'))).toBe('Confirmation link'));
      expect(requests(sent, 'POST', /email$/)[0].body).toEqual({ email: 'new@example.com', password: 'my password' });
      // The last page is remembered on the server.
      expect(requests(sent, 'PATCH', /prefs$/).map(item => item.body)).toEqual([]);
    });

    it('applies the region everywhere: the date format changes the dates in a list', async () => {
      const { host, sent } = start(routes([['GET', /\/api\/order\?/, screen.orders_open]]), '/settings/appearance');
      await until(() => expect(text(host.querySelector('.set-head h1'))).toBe('Appearance & region'));
      const date = host.querySelector<HTMLElement>('button[aria-label="Date format"]')!;
      expect(choiceValues(date)).toEqual(['d MMM yyyy', 'dd-MM-yyyy', 'yyyy-MM-dd', 'MM/dd/yyyy']);
      choose(date, 'yyyy-MM-dd');
      await until(() => expect(lastToast()).toBe('Saved'));
      expect(requests(sent, 'PATCH', /prefs$/).map(item => item.body)).toEqual([{ last_page: 'appearance' }, { date: 'yyyy-MM-dd' }]);
      click(byText(host, '.nav-item', 'Orders'));
      await until(() => expect(text(host.querySelector('tbody tr[data-key]'))).toContain('2026-10-20'));
    });

    it('shows sidebar counts once, without fetching them again on every saved preference', async () => {
      const { host, sent } = start(routes([['GET', /\/api\/(customer|product|order|contact)\?/, screen.contacts]], me(body => { body.prefs.counts = true; })), '/settings/appearance');
      await until(() => expect(host.querySelector('.nav-item .count')).not.toBeNull());
      const counted = () => sent.filter(item => /\/api\/(customer|product|order|contact)\?/.test(item.url)).length;
      const before = counted();
      click(byText(host, '.set-choice', /^Compact/));
      await until(() => expect(lastToast()).toBe('Saved'));
      expect(counted()).toBe(before);
    });

    it('turns on Enter moves to the next field, off by default', async () => {
      const { host, sent } = start(routes(), '/settings/appearance');
      const toggle = () => host.querySelector<HTMLButtonElement>('[role="switch"][aria-label="Enter moves to the next field"]');
      await until(() => expect(toggle()).not.toBeNull());
      expect(toggle()!.getAttribute('aria-checked')).toBe('false');
      click(toggle());
      await until(() => expect(requests(sent, 'PATCH', /\/api\/_settings\/me\/prefs$/).map(item => item.body)).toContainEqual({ enter_next: true }));
    });

    it('starts with the region from the server and keeps untranslated Arabic English, left to right', async () => {
      const { host } = start(routes([['GET', /\/api\/order\?/, screen.orders_open]], me(body => { body.prefs.date = 'd MMM yyyy'; body.prefs.lang = 'ar'; })), '/app/order');
      await until(() => expect(text(host.querySelector('tbody tr[data-key]'))).toContain('20 Oct 2026'));
      // The interface text is English until a translation ships: lang and dir follow the text, not the choice.
      expect(document.documentElement.lang).toBe('en');
      expect(document.documentElement.dir).toBe('');
    });

    it('turns on two-step sign-in and shows the backup codes once', async () => {
      const { host, sent } = start(routes([
        ['POST', /\/api\/_settings\/me\/two-step$/, { status: 200, etag: null, body: { secret: 'JBSWY3DPEHPK3PXP', uri: 'otpauth://totp/x' } }],
        ['POST', /\/api\/_settings\/me\/two-step\/confirm$/, { status: 200, etag: null, body: { codes: ['abcd-efgh', 'jkmn-pqrs'] } }],
      ], me(body => { body.security.two_step.available = true; })), '/settings/security');
      await until(() => expect(byText(host, 'button', 'Set up')).not.toBeNull());
      click(byText(host, 'button', 'Set up'));
      await until(() => expect(document.querySelector('#ra-password')).not.toBeNull());
      expect(document.querySelector('#ra-code')).toBeNull();
      typeInto(document.querySelector<HTMLInputElement>('#ra-password')!, 'my password');
      click(byText(document.body, '.modal button', 'Continue'));
      await until(() => expect(text(document.querySelector('.set-key code'))).toBe('JBSW Y3DP EHPK 3PXP'));
      expect(requests(sent, 'POST', /two-step$/)[0].body).toEqual({ password: 'my password' });
      typeInto(document.querySelector<HTMLInputElement>('#tfa-code')!, '123456');
      click(byText(document.body, '.modal button', 'Turn on'));
      await until(() => expect(text(document.querySelector('.modal h2'))).toBe('Backup codes'));
      expect([...document.querySelectorAll('.set-codes span')].map(text)).toEqual(['abcd-efgh', 'jkmn-pqrs']);
      expect(requests(sent, 'POST', /confirm$/)[0].body).toEqual({ code: '123456' });
    });

    it('asks only for a code before making new backup codes when two-step sign-in is on', async () => {
      const { host, sent } = start(routes([['POST', /\/api\/_settings\/me\/two-step\/codes$/, { status: 200, etag: null, body: { codes: ['abcd-efgh'] } }]],
        me(body => { body.security.two_step = { on: true, since: 1793534400, agent: 'a browser', codes: 3, required: false, available: true, verified: true }; })), '/settings/security');
      await until(() => expect(byText(host, 'button', 'Make new codes')).not.toBeNull());
      expect(text(host.querySelector('.set-sec:nth-of-type(2) .set-row p'))).toContain('from a browser. 3 backup codes left.');
      click(byText(host, 'button', 'Make new codes'));
      expect(document.querySelector('#ra-password')).toBeNull();
      click(byText(document.body, '.modal button', 'Make new codes'));
      expect(text(document.querySelector('.modal .err'))).toBe('Enter a code from your app, or a backup code.');
      typeInto(document.querySelector<HTMLInputElement>('#ra-code')!, '123456');
      click(byText(document.body, '.modal button', 'Make new codes'));
      await until(() => expect(text(document.querySelector('.modal h2'))).toBe('Backup codes'));
      expect(requests(sent, 'POST', /codes$/)[0].body).toEqual({ code: '123456' });
    });

    it('asks for a code with a new password when two-step sign-in is on, and offers to revoke API keys', async () => {
      const { host, sent } = start(routes([['POST', /\/api\/_settings\/me\/password$/, { status: 200, etag: null, body: { changed: true, revoked_keys: 2 } }]],
        me(body => { body.security.two_step = { on: true, since: 1793534400, agent: 'a browser', codes: 3, required: false, available: true, verified: true }; body.security.api_keys = 2; })),
        '/settings/security');
      await until(() => expect(byText(host, 'button', 'Change password')).not.toBeNull());
      click(byText(host, 'button', 'Change password'));
      const box = byText(host, '[role="checkbox"]', 'Also revoke API keys (2 active)')!;
      expect(box.getAttribute('aria-checked')).toBe('false');
      typeInto(host.querySelector<HTMLInputElement>('#pw-cur')!, 'old password here');
      typeInto(host.querySelector<HTMLInputElement>('#pw-new')!, 'a brand new long password');
      typeInto(host.querySelector<HTMLInputElement>('#pw-again')!, 'a brand new long password');
      click(byText(host, 'button', 'Update password'));
      await until(() => expect(text(host)).toContain('Enter a code from your app, or a backup code.'));
      typeInto(host.querySelector<HTMLInputElement>('#pw-code')!, '123456');
      click(box);
      click(byText(host, 'button', 'Update password'));
      await until(() => expect(requests(sent, 'POST', /password$/)).toHaveLength(1));
      expect(requests(sent, 'POST', /password$/)[0].body).toEqual({ current: 'old password here', new: 'a brand new long password', code: '123456', revoke_keys: true });
      await until(() => expect(lastToast()).toBe('Password changed. Other devices were signed out and your API keys revoked.'));
    });

    it('cannot turn two-step sign-in off when the role requires it', async () => {
      const { host } = start(routes([], me(body => { body.security.two_step = { on: true, since: 1793534400, agent: 'a browser', codes: 8, required: true, available: true, verified: true }; })), '/settings/security');
      await until(() => expect(byText(host, 'button', 'Turn off')).not.toBeNull());
      expect((byText(host, 'button', 'Turn off') as HTMLButtonElement).disabled).toBe(true);
      expect(text(host.querySelector('.set-sec:nth-of-type(2) .set-sec-h p'))).toBe('Required for the admin role in this workspace.');
    });

    it('finds any setting by its label, app settings included', async () => {
      const { host } = start(routes(), '/settings/profile');
      await until(() => expect(host.querySelector('.set-search input')).not.toBeNull());
      typeInto(host.querySelector<HTMLInputElement>('.set-search input')!, 'payment');
      await until(() => expect(text(host.querySelector('.set-nav-item.hit'))).toBe('Sales: Default payment termsSales settings'));
      click(host.querySelector('.set-nav-item.hit'));
      await until(() => expect(location.pathname).toBe('/settings/app/sales'));
      typeInto(host.querySelector<HTMLInputElement>('.set-search input')!, 'nothing like this');
      await until(() => expect(text(host.querySelector('.set-none'))).toBe('No setting matches.'));
    });
  });

  describe('connections', () => {
    it('shows the personal API keys page in the Settings shell', async () => {
      const { host, sent } = start(routes([['GET', /\/api\/_settings\/me\/keys$/, { status: 200, etag: null, body: { items: [], models: [{ name: 'Customer', label: 'Customer' }] } }]]), '/settings/keys');
      await until(() => expect(text(host)).toContain("No keys. Most people don't need one."));
      expect(text(host.querySelector('.set-nav-item.on'))).toBe('API keys');
      expect(text(host.querySelector('.crumbs .cur'))).toBe('API keys');
      expect(requests(sent, 'GET', /\/api\/_settings\/me\/keys$/)).toHaveLength(1);
    });

    it('shows remote assistants and keeps the local evlet mcp steps on the AI page', async () => {
      const ai = { enabled: true, writes: false, address: 'http://127.0.0.1:8000/_/mcp', clients: [], requests: [], apps: ['sales'], chosen: null };
      const { host } = start(routes([['GET', /\/api\/_settings\/me\/ai$/, { status: 200, etag: null, body: ai }]]), '/settings/ai');
      await until(() => expect(text(host)).toContain('http://127.0.0.1:8000/_/mcp'));
      expect(text(host)).toContain('Add custom connector');
      expect(text(host)).toContain('evlet mcp --session ~/.evlet/session.json');
      expect(text(host)).toContain('evlet login --url');
      expect(text(host.querySelector('.crumbs .cur'))).toBe('AI');
    });

    it('shows the personal mailbox page in the Settings shell', async () => {
      const email = { allowed: true, providers: { microsoft: true, google: false }, shared: 'noreply@acme.test', mailbox: null };
      const { host, sent } = start(routes([['GET', /\/api\/_settings\/me\/mailbox$/, { status: 200, etag: null, body: email }]]), '/settings/email');
      await until(() => expect(text(host)).toContain('Microsoft 365'));
      expect(text(host.querySelector('.crumbs .cur'))).toBe('Your email');
      expect(requests(sent, 'GET', /\/api\/_settings\/me\/mailbox$/)).toHaveLength(1);
    });
  });

  describe('app settings', () => {
    it('keeps server-owned shared settings disabled and out of saves, including resets', async () => {
      const settings = copy(screen.settings_app);
      const [terms, vat, lock] = settings.body.sections[0].fields;
      terms.read_only = true; terms.value = 60;
      lock.read_only = true; lock.value = false;
      const days = settings.body.sections[1].fields[0];
      days.read_only = true; days.value = ['mon'];
      settings.body.sections[0].fields.push({ ...settings.body.preferences[0], read_only: true, value: 'tax' });
      const { host, sent } = start(routes([['GET', /\/api\/_settings\/app\/sales$/, settings],
        ['PATCH', /\/api\/_settings\/app\/sales$/, settings]]), '/settings/app/sales');
      await until(() => expect(text(host.querySelector('.set-head h1'))).toBe('Sales settings'));
      const termsInput = host.querySelector<HTMLInputElement>('input[aria-label="Default payment terms"]')!;
      const lockInput = host.querySelector<HTMLButtonElement>('[aria-label="Lock orders once they are sent"]')!;
      const formatInput = host.querySelector<HTMLButtonElement>('[aria-label="My default print format"]')!;
      const dayInputs = [...host.querySelectorAll<HTMLButtonElement>('.set-multi button')];
      for (const input of [termsInput, lockInput, formatInput, ...dayInputs]) expect(input.disabled).toBe(true);
      expect(termsInput.value).toBe('60');
      expect(lockInput.getAttribute('aria-checked')).toBe('false');
      expect(text(formatInput)).toBe('Tax');
      expect(host.querySelector('[aria-label="Back to default"]')).toBeNull();
      // DOM tampering cannot add a server-owned setting to the local draft either.
      termsInput.disabled = false;
      typeInto(termsInput, '90');
      lockInput.disabled = false; click(lockInput);
      dayInputs[1].disabled = false; click(dayInputs[1]);
      expect(host.querySelector('.set-bar')).toBeNull();
      typeInto(host.querySelector<HTMLInputElement>(`input[aria-label="${vat.label}"]`)!, '7.5');
      click(byText(host, '.set-bar button', 'Save for everyone'));
      await until(() => expect(requests(sent, 'PATCH', /app\/sales$/)).toHaveLength(1));
      expect(requests(sent, 'PATCH', /app\/sales$/)[0].body).toEqual({ values: { vat: '7.50' } });
    });

    it('keeps server-owned personal preferences visible but never patches them', async () => {
      const settings = copy(screen.settings_app);
      settings.body.preferences[0].read_only = true;
      const locked = settings.body.sections.flatMap((group: any) => group.fields)
        .filter((field: any) => ['terms', 'lock', 'days'].includes(field.name))
        .map((field: any) => ({ ...field, read_only: true }));
      settings.body.preferences.push(...locked);
      const { host, sent } = start(routes([['GET', /\/api\/_settings\/app\/sales$/, settings],
        ['PATCH', /\/api\/_settings\/me\/app\/sales$/, { status: 200, etag: null, body: {} }]]), '/settings/app/sales');
      await until(() => expect(text(host.querySelector('.set-head h1'))).toBe('Sales settings'));
      click(byText(host, '.tabs button', 'Just for you'));
      const format = host.querySelector<HTMLButtonElement>('[aria-label="My default print format"]')!;
      const terms = host.querySelector<HTMLInputElement>('[aria-label="Default payment terms"]')!;
      const lock = host.querySelector<HTMLButtonElement>('[aria-label="Lock orders once they are sent"]')!;
      const days = [...host.querySelectorAll<HTMLButtonElement>('.set-multi button')];
      for (const input of [format, terms, lock, ...days]) expect(input.disabled).toBe(true);
      expect(text(format)).toBe('Standard');
      terms.disabled = false; typeInto(terms, '90');
      lock.disabled = false; click(lock);
      days[0].disabled = false; click(days[0]);
      expect(requests(sent, 'PATCH', /me\/app\/sales$/)).toHaveLength(0);
      click(host.querySelector('[aria-label="Copy me on orders I send"]'));
      await until(() => expect(requests(sent, 'PATCH', /me\/app\/sales$/)).toHaveLength(1));
      expect(requests(sent, 'PATCH', /me\/app\/sales$/)[0].body).toEqual({ cc_me: true });
    });

    it('saves shared settings through the save bar and shows the default with a reset', async () => {
      const { host, sent } = start(routes([['GET', /\/api\/_settings\/app\/sales$/, screen.settings_app],
        ['PATCH', /\/api\/_settings\/app\/sales$/, screen.settings_app_saved]]), '/settings/app/sales');
      await until(() => expect(text(host.querySelector('.set-head h1'))).toBe('Sales settings'));
      expect([...host.querySelectorAll('.set-sec-h h2')].map(text)).toEqual(['Orders', 'Work week']);
      const terms = host.querySelector<HTMLInputElement>('input[aria-label="Default payment terms"]')!;
      expect(terms.closest('.set-affix')!.querySelector('.suf')!.textContent).toBe('days');
      typeInto(terms, '45');
      await until(() => expect(text(host.querySelector('.set-bar strong'))).toBe('1 unsaved change'));
      expect(text(host.querySelector('.set-default'))).toBe('Default: 30 days');
      click(byText(host, '.set-multi .chip', 'Fri'));
      await until(() => expect(text(host.querySelector('.set-bar strong'))).toBe('2 unsaved changes'));
      click(byText(host, '.set-bar button', 'Save for everyone'));
      await until(() => expect(lastToast()).toBe('2 settings saved for everyone'));
      expect(requests(sent, 'PATCH', /app\/sales$/)[0].body).toEqual({ values: { terms: 45, days: ['mon', 'tue', 'wed', 'thu'] } });
      expect(host.querySelector('.set-bar')).toBeNull();
      click(byText(host, '.tabs button', 'Just for you'));
      expect(text(host.querySelector('.set-callout'))).toBe('Only for you. These save as you change them.');
    });

    it('shows shared settings read only with the lock note to people who cannot change them', async () => {
      const { host } = start(routes([['GET', /\/api\/_settings\/app\/sales$/, screen.viewer_settings_app]],
        me(body => { body.apps[0].can_edit = false; })), '/settings/app/sales');
      await until(() => expect(host.querySelector('.set-callout.warn')).not.toBeNull());
      expect(text(host.querySelector('.set-callout.warn'))).toBe('You can see these settings but not change them. They apply to everyone using Sales. Ask someone with the editor role or an admin.');
      expect(host.querySelector<HTMLInputElement>('input[aria-label="Default payment terms"]')!.disabled).toBe(true);
      expect(host.querySelector('.set-nav-item.on .set-lock')).not.toBeNull();
    });
  });

  describe('two-step sign-in', () => {
    it('asks for a code after the password and signs in with it', async () => {
      let signedIn = false;
      const { host, sent } = start([
        ['GET', /\/api\/auth\/session$/, () => signedIn ? recorded.session : recorded.session_anonymous],
        ['POST', /\/api\/auth\/login$/, sent => sent.body.ticket
          ? (sent.body.code === '654321' ? (signedIn = true, recorded.login) : { status: 401, etag: null, body: { error: 'That code is not right. Try again.' } })
          : { status: 200, etag: null, body: { two_step: 'code', ticket: 'fixture-ticket' } }],
        ['GET', /\/api\/schema$/, screen.schema],
        ['GET', /\/api\/customer\?/, screen.customers_page1],
      ], '/login');
      await until(() => expect(text(host.querySelector('h1'))).toBe('Welcome back'));
      typeInto(host.querySelector<HTMLInputElement>('#ev-username')!, 'admin');
      typeInto(host.querySelector<HTMLInputElement>('#ev-password')!, 'a sufficiently long password');
      host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
      await until(() => expect(text(host.querySelector('h1'))).toBe('Two-step sign-in'));
      typeInto(host.querySelector<HTMLInputElement>('#tfa-code')!, '111111');
      host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
      await until(() => expect(text(host.querySelector('[role="alert"]'))).toBe('That code is not right. Try again.'));
      typeInto(host.querySelector<HTMLInputElement>('#tfa-code')!, '654321');
      host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
      await until(() => expect(location.pathname).toBe('/app/customer'));
      expect(requests(sent, 'POST', /login$/).map(item => item.body)).toEqual([{ username: 'admin', password: 'a sufficiently long password' },
        { ticket: 'fixture-ticket', code: '111111' }, { ticket: 'fixture-ticket', code: '654321' }]);
    });
  });
});

describe('region dates', () => {
  afterEach(() => { setRegion({}); cleanup(); });

  describe("today in the person's time zone", () => {
    it('is the date in the given zone, not always GST', () => {
      const late = new Date('2026-11-20T21:30:00Z');
      expect(todayIn('UTC', late)).toBe('2026-11-20');
      expect(todayIn('Asia/Dubai', late)).toBe('2026-11-21');
      expect(todayGst(late)).toBe('2026-11-21');
      setRegion({ zone: 'UTC' });
      expect(todayDate(late)).toBe('2026-11-20');
      setRegion({ zone: 'America/New_York' });
      expect(todayDate(new Date('2026-11-21T02:00:00Z'))).toBe('2026-11-20');
    });
  });

  describe('week starts on', () => {
    const heads = () => [...document.querySelectorAll('.cal-head [role="columnheader"]')].map(cell => cell.getAttribute('aria-label'));

    it('orders the calendar and This week by the chosen first day', () => {
      render(() => Calendar({ value: () => '2026-11-04', onPick: () => undefined }));
      expect(heads()[0]).toBe('Monday');
      expect(Object.fromEntries(rangePresets('2026-11-04').map(item => [item.label, item.range]))['This week']).toEqual(['2026-11-02', '2026-11-08']);
      cleanup();
      setRegion({ week: 'sun' });
      render(() => Calendar({ value: () => '2026-11-04', onPick: () => undefined }));
      expect(heads()).toEqual(['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']);
      // The first row starts on the Sunday on or before the 1st (1 Nov 2026 is a Sunday).
      expect(document.querySelector('.cal-day')!.getAttribute('data-day')).toBe('2026-11-01');
      expect(Object.fromEntries(rangePresets('2026-11-04').map(item => [item.label, item.range]))['This week']).toEqual(['2026-11-01', '2026-11-07']);
      setRegion({ week: 'sat' });
      expect(Object.fromEntries(rangePresets('2026-11-04').map(item => [item.label, item.range]))['This week']).toEqual(['2026-10-31', '2026-11-06']);
    });
  });
});
