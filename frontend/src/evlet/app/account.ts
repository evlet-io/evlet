// The signed-in person's settings that the desk needs on every page: loading and applying them, the theme
// choice, the account menu's password dialog and the two-step steps sign-in shares. The Settings pages
// themselves (app/settings.ts) load when first opened.

import { html, type Child } from '../dom';
import { ApiError, ValidationError, type ApiClient, type User } from '../api';
import { cell, derive, type Cell } from '../reactive';
import { setRegion, type DateFormat, type NumberFormat, type WeekStart } from '../model/format';
import { Avatar, Button, Checkbox, Icon } from '../ui/base';
import { DialogFooter, copyText, openModal, toast } from '../ui/layers';
import { applyTheme, type Theme } from '../ui/theme';
import { humanize } from '../ui/kinds';
import type { UnsavedInfo } from './client';
import './settings.css';

export interface Me {
  user: User;
  portal: boolean;
  pages: string[];
  apps: Array<{ id: string; title: string; can_edit: boolean; labels: string[] }>;
  last_page: string;
  controls: boolean;
  /** May use the workspace override routes (/api/_controls/workspaces): the same check those routes make. */
  customize_workspaces: boolean;
  development: boolean;
  /** Eva answers this person (/api/_eva). False: Eva is not configured, off, or not allowed; the UI never asks. */
  eva?: boolean;
  /** The built-in System Administrator: only its email address can change in its profile. */
  builtin?: boolean;
  profile: { full_name: string; short_name: string; title: string; phone: string; email: string; signature: string; photo: boolean };
  prefs: { theme: Theme; density: 'comfortable' | 'compact'; text: 'default' | 'large'; start: string; counts: boolean; lang: string; tz: string; date: DateFormat; num: NumberFormat; week: string;
    /** Enter moves to the next field in forms (off by default). */ enter_next?: boolean;
    /** Keep unsaved changes when I leave a record; missing means on. */
    keep_unsaved?: boolean };
  /** Unsaved changes kept on leave: the person's limits and how many entries they have (app/unsaved.ts). */
  unsaved?: UnsavedInfo;
  notifications: { events: Array<{ group: string; items: Array<{ key: string; label: string; locked: boolean; channels: [boolean, boolean] }> }>; quiet: { on: boolean; from: string; to: string } };
  security: {
    password_min: number;
    two_step: { on: boolean; since: number | null; agent: string; codes: number; required: boolean; available: boolean; verified: boolean };
    sessions: Array<{ id: string; current: boolean; started: number | null; expires: number; agent: string; realm: string }>;
    /** Active API keys, for the choice to revoke them with a password change. */
    api_keys?: number;
  };
}

export const PAGES: Record<string, [title: string, icon: string, group: string]> = {
  profile: ['Profile', 'user', 'Your account'], appearance: ['Appearance & region', 'sun', 'Your account'],
  security: ['Sign-in & security', 'lock', 'Your account'], notifications: ['Notifications', 'bell', 'Your account'],
  email: ['Your email', 'mail', 'Connections'], ai: ['AI', 'sparkles', 'Connections'], keys: ['API keys', 'hash', 'Connections'],
};

/** Read the signed-in person's settings; null when the server has none (an older server). */
export async function loadMe(api: ApiClient): Promise<Me | null> {
  try { return (await api.request<Me>('GET', '/api/_settings/me')).data; }
  catch { return null; }
}

/** Apply the theme, region and language everywhere: lists, forms and the page direction. Without a
 * person (signed out) the theme stays as it is, so the sign-in page keeps this device's theme. */
export function applyMe(me: Me | null) {
  if (me) applyTheme(me.prefs.theme);
  setRegion(me ? { date: me.prefs.date, number: me.prefs.num, zone: me.prefs.tz, week: me.prefs.week as WeekStart } : {});
  // The page's language and direction follow the text actually shown: a language without a
  // translation keeps English text, so the page stays lang="en", left to right (no Arabic voice or
  // mirrored layout over English words). The saved choice applies once its translation ships.
  const root = document.documentElement, lang = me?.prefs.lang ?? 'en';
  root.lang = TRANSLATED.has(lang) ? lang : 'en';
  if (root.lang === 'ar') root.dir = 'rtl'; else root.removeAttribute('dir');
}

/** Languages the interface text is translated into. */
export const TRANSLATED = new Set(['en']);

export const displayName = (me: Me | null, fallback: string) => me?.profile.short_name || me?.profile.full_name || fallback;
export const photoUrl = (version: number) => `/api/_settings/me/photo?v=${version}`;

/** The person's photo, or their initials. */
export function PersonMark(name: () => string, photo: () => boolean, version: Cell<number>, size: 'md' | 'lg' | 'xl' = 'md'): Node {
  return html`${() => photo() ? html`<img class=${`avatar ${size === 'md' ? '' : size} set-photo`} alt="" src=${photoUrl(version.get())}>` : Avatar({ name: name(), size })}`;
}

/** Choose a theme from the account menu, the sidebar or the palette: it shows at once and is saved like
 * the Appearance page saves it. A refused save puts the earlier theme back. */
export async function chooseTheme(api: ApiClient, me: Cell<Me | null>, theme: Theme) {
  const before = me.peek();
  if (!before || before.prefs.theme === theme) return;
  const next = { ...before, prefs: { ...before.prefs, theme } };
  applyMe(next);
  me.set(next);
  try { await api.request('PATCH', '/api/_settings/me/prefs', { body: { theme } }); }
  catch (failure) {
    if (me.peek() === next) { applyMe(before); me.set(before); }
    fail(failure);
  }
}

export const fail = (failure: unknown, fallback = 'That did not save. Try again.') =>
  toast(failure instanceof ValidationError ? Object.values(failure.fields ?? {})[0] ?? failure.message : failure instanceof ApiError ? failure.message : fallback, { tone: 'error' });

export const callout = (tone: 'info' | 'warn', icon: string, text: Child) => html`<div class=${`set-callout ${tone}`}>${Icon(icon, { size: 'sm' })}<span>${text}</span></div>`;

/** What a password shorter than the workspace's minimum gets told. */
export const tooShort = (minimum: number) => minimum <= 1 ? 'Enter a password.' : `Your workspace needs at least ${minimum} characters.`;

/** Whether this person can change their password in Settings, so the account menu offers it too. */
export const canChangePassword = (me: Me | null) => Boolean(me?.pages.includes('security'));

/** Change password from the account menu: the same form as Settings, in a small dialog. */
export function openPasswordDialog(api: ApiClient, me: Cell<Me | null>) {
  const current = me.peek();
  if (!current) return;
  let form!: ReturnType<typeof passwordForm>;
  openModal({ title: 'Change password', icon: 'lock', narrow: true, className: 'set-pw-dialog', onSubmit: () => void form.submit(),
    body: close => {
      form = passwordForm(api, current, () => { close(); void loadMe(api).then(fresh => { if (fresh && me.peek() === current) me.set(fresh); }); });
      return form.fields;
    },
    footer: close => DialogFooter({ note: 'Other devices are signed out after the change.', cancel: close,
      submit: { label: 'Change password', disabled: form.busy, onClick: () => void form.submit() } }) });
}

const PASSWORD_FIELDS: Record<string, [id: string, label: string]> = {
  current: ['pw-cur', 'Current password'], new: ['pw-new', 'New password'], again: ['pw-again', 'Type it again'], code: ['pw-code', 'Code from your app'],
};

/**
 * The change-password form Settings and the account menu share: current, new and again, a code when
 * two-step sign-in is on, and the choice to revoke API keys. It checks the workspace's minimum length
 * and the repeat before sending, and shows the server's answer under the field it names.
 */
export function passwordForm(api: ApiClient, me: Me, done: () => void) {
  const minimum = me.security.password_min;
  const enrolled = me.security.two_step.on, keys = me.security.api_keys ?? 0;
  const current = cell(''), next = cell(''), again = cell(''), code = cell(''), revoke = cell(false), busy = cell(false);
  // An error names the field it came from ('' for the form as a whole, or the server without a field).
  const error = cell<{ field: string; text: string } | null>(null);
  const score = derive(() => { const value = next.get(); return Math.min(4, Number(value.length >= minimum) + Number(value.length >= 20) + Number(/[A-Z]/.test(value) && /[a-z]/.test(value)) + Number(/[0-9\W]/.test(value))); });
  const errorId = (field: string) => `${PASSWORD_FIELDS[field][0]}-err`;
  const fieldError = (field: string) => () => error.get()?.field === field ? html`<span class="err" id=${errorId(field)} role="alert">${error.get()!.text}</span>` : null;
  const input = (field: string, value: Cell<string>, auto: string, extra: Record<string, string> = {}) => {
    const [id, label] = PASSWORD_FIELDS[field] ?? [`pw-${field}`, ''];
    return html`<input class="input" id=${id} type=${field === 'code' ? 'text' : 'password'} autocomplete=${auto} aria-label=${label || null} maxlength=${extra.maxlength ?? null}
      aria-invalid=${() => error.get()?.field === field ? 'true' : null} aria-describedby=${() => error.get()?.field === field ? errorId(field) : null} prop:value=${value}
      on:input=${(event: Event) => { value.set((event.target as HTMLInputElement).value); error.set(null); }}>`;
  };
  const show = (field: string, text: string) => {
    error.set({ field, text });
    const id = PASSWORD_FIELDS[field]?.[0];
    if (id) queueMicrotask(() => document.getElementById(id)?.focus());
  };
  const submit = async () => {
    if (busy.peek()) return;
    if (!current.peek()) return show('current', 'Enter your current password.');
    if (next.peek().length < minimum) return show('new', tooShort(minimum));
    if (next.peek() !== again.peek()) return show('again', "The two new passwords don't match.");
    if (enrolled && !code.peek().trim()) return show('code', 'Enter a code from your app, or a backup code.');
    busy.set(true);
    try {
      await api.request('POST', '/api/_settings/me/password', { body: { current: current.peek(), new: next.peek(),
        ...(enrolled ? { code: code.peek().trim() } : {}), ...(keys ? { revoke_keys: revoke.peek() } : {}) } });
      toast(revoke.peek() ? 'Password changed. Other devices were signed out and your API keys revoked.' : 'Password changed. Other devices were signed out.');
      done();
    } catch (failure) {
      if (failure instanceof ValidationError && failure.fields && Object.keys(failure.fields).length) {
        const [field, text] = Object.entries(failure.fields)[0];
        if (field in PASSWORD_FIELDS) show(field, text); else show('', `${humanize(field)}: ${text}`);
      } else show('', failure instanceof ApiError ? `The server said: ${failure.message}` : 'That did not reach the server. Try again.');
    } finally { busy.set(false); }
  };
  const fields = html`<div class="set-form">
    <div class="set-field full"><label for="pw-cur">Current password</label>${input('current', current, 'current-password')}${fieldError('current')}</div>
    <div class="set-field"><label for="pw-new">New password</label>${input('new', next, 'new-password')}
      <div class="set-meter"><i style:width=${() => next.get() ? `${(score.get() + 1) * 20}%` : '0'} class=${() => `s${score.get()}`}></i></div>
      <span class="hint" id="pw-rules">${() => next.get().length < minimum ? `${minimum <= 1 ? 'Any password will do.' : `At least ${minimum} characters.`}${next.get().length ? ` ${minimum - next.get().length} more to go.` : ''}` : 'Long enough. A short sentence is easy to remember.'}</span>
      ${fieldError('new')}</div>
    <div class="set-field"><label for="pw-again">Type it again</label><input class="input" id="pw-again" type="password" autocomplete="new-password" aria-label="Type it again"
      aria-invalid=${() => error.get()?.field === 'again' || (again.get() && again.get() !== next.get()) ? 'true' : null}
      aria-describedby=${() => error.get()?.field === 'again' ? errorId('again') : null} prop:value=${again}
      on:input=${(event: Event) => { again.set((event.target as HTMLInputElement).value); error.set(null); }}>
      ${() => error.get()?.field === 'again' ? fieldError('again')()
        : again.get() && again.get() !== next.get() ? html`<span class="err">The two passwords don't match.</span>` : null}</div>
    ${enrolled ? html`<div class="set-field"><label for="pw-code">Code from your app, or a backup code</label>${input('code', code, 'one-time-code', { maxlength: '9' })}${fieldError('code')}</div>` : null}
    ${keys ? html`<div class="set-field full">${Checkbox({ checked: revoke, label: `Also revoke API keys (${keys} active)` })}
      <span class="hint">Scripts and tools that use them stop working. Leave it unticked to keep them.</span></div>` : null}
    ${() => error.get()?.field === '' ? html`<div class="set-field full" role="alert">${callout('warn', 'info', error.get()!.text)}</div>` : null}</div>`;
  return { fields, submit, busy };
}

/** The set-up steps, shared with sign-in when a role requires two-step sign-in. */
export function TwoStepSetup(secret: string, code: Cell<string>, error: Cell<string>): Node {
  const grouped = secret.replace(/(.{4})/g, '$1 ').trim();
  return html`<ol class="set-steps"><li>Open an authenticator app, such as Microsoft Authenticator or Google Authenticator.</li>
    <li>Add an account with this key: <span class="set-key"><code>${grouped}</code>${Button({ label: 'Copy', size: 'small', icon: 'copy', onClick: () => void copyText(secret, 'the key') })}</span></li>
    <li>Type the 6-digit code it shows.</li></ol>
    <div class="set-field"><label for="tfa-code">Code</label><input class="input set-code" id="tfa-code" inputmode="numeric" maxlength="6" autocomplete="one-time-code" placeholder="123456"
      prop:value=${code} on:input=${(event: Event) => { code.set((event.target as HTMLInputElement).value.replace(/\D/g, '').slice(0, 6)); error.set(''); }}>
      ${() => error.get() ? html`<span class="err">${error.get()}</span>` : null}</div>`;
}

/** Backup codes are shown once, right after they are made. */
export function showCodes(codes: string[]) {
  openModal({ title: 'Backup codes', icon: 'lock', narrow: true,
    body: () => html`<p class="set-p">Each code works once, if you lose your phone. Keep them somewhere safe, like a password manager. They won't be shown again.</p>
      <div class="set-codes">${codes.map(code => html`<span>${code}</span>`)}</div>`,
    footer: close => html`${Button({ label: 'Copy', icon: 'copy', onClick: () => void copyText(codes.join(' '), 'the codes') })}${Button({ label: 'Done', variant: 'primary', onClick: close })}` });
}
