// The stylesheets, read from disk: the theme tokens (both dark blocks the same, every text and mark pair readable in
// both themes, no colour literals outside them), and the layout rules the screens rely on.
import { describe, expect, it } from 'vitest';
import { rule, source } from './app-helpers';

const node = (globalThis as any).process;
const fs = node.getBuiltinModule('node:fs');
const SRC = `${node.cwd()}/src/evlet/`;
const STYLES = source('ui/styles.css'), SCREENS = source('app/screens.css');

describe('theme tokens', () => {
  const block = (css: string, opener: string) => {
    const at = css.indexOf(opener);
    if (at < 0) throw new Error(`No ${opener} block`);
    return css.slice(at + opener.length, css.indexOf('}', at));
  };
  const tokens = (body: string) => Object.fromEntries([...body.matchAll(/(--[a-z0-9-]+)\s*:\s*([^;]+?)\s*(?:;|$)/g)].map(match => [match[1], match[2]]));
  const LIGHT = tokens(block(STYLES, ':root{'));
  const SYSTEM_DARK = tokens(block(STYLES, '@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){'));
  const DARK = tokens(block(STYLES, ':root[data-theme="dark"]{'));

  const rgb = (value: string): number[] => {
    const hex = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(value.trim());
    if (!hex) throw new Error(`Not a solid colour: ${value}`);
    const full = hex[1].length === 3 ? [...hex[1]].map(ch => ch + ch).join('') : hex[1];
    return [0, 2, 4].map(at => parseInt(full.slice(at, at + 2), 16));
  };
  const luminance = (value: string) => {
    const [r, g, b] = rgb(value).map(channel => { const c = channel / 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const contrast = (a: string, b: string) => { const [high, low] = [luminance(a), luminance(b)].sort((x, y) => y - x); return (high + 0.05) / (low + 0.05); };

  const GROUNDS = ['--bg', '--bg-subtle', '--bg-muted', '--side-bg', '--page-bg', '--surface'];
  const TINTS = ['blue', 'green', 'amber', 'rose', 'violet', 'teal', 'slate'];
  // [text or mark, background, minimum]: 4.5:1 for text, 3:1 for icons, focus rings and borders that carry meaning.
  const PAIRS: Array<[string, string, number]> = [
    ...['--fg', '--fg-2', '--fg-3'].flatMap(fg => GROUNDS.map(bg => [fg, bg, 4.5] as [string, string, number])),
    ...['--fg', '--fg-2', '--fg-3', '--accent'].map(fg => [fg, '--accent-soft', 4.5] as [string, string, number]),
    ...GROUNDS.map(bg => ['--accent', bg, 4.5] as [string, string, number]),
    ['--accent-fg', '--accent-solid', 4.5], ['--accent-fg', '--accent-solid-hover', 4.5],
    ['--inverse-fg', '--inverse-bg', 4.5], ['--inverse-ok', '--inverse-bg', 4.5],
    ...TINTS.flatMap(tint => [[`--t-${tint}`, `--t-${tint}-bg`, 4.5], [`--t-${tint}`, '--surface', 4.5], [`--t-${tint}`, '--bg', 4.5],
      ['--on-tint', `--t-${tint}`, 4.5]] as Array<[string, string, number]>),
    ...['--bg', '--surface', '--bg-muted'].flatMap(bg => [['--fg-4', bg, 3], ['--accent', bg, 3], ['--t-rose', bg, 3]] as Array<[string, string, number]>),
  ];

  it('keeps the two dark blocks the same and gives every colour token a dark value', () => {
    expect(SYSTEM_DARK).toEqual(DARK);
    expect(block(STYLES, ':root{')).toContain('color-scheme:light');
    expect(block(STYLES, ':root[data-theme="dark"]{')).toContain('color-scheme:dark');
    // Fonts, sizes, radii and the theme pictures are the same in both themes.
    const constant = /^--(font|mono|r|r-sm|r-lg|r-card|sidebar-w|topbar-h|doc-side-w|page-gutter|page-gap|swatch-.*)$/;
    expect(Object.keys(LIGHT).filter(name => !constant.test(name) && !(name in DARK))).toEqual([]);
    expect(Object.keys(DARK).filter(name => !(name in LIGHT))).toEqual([]);
  });

  it.each([['light', LIGHT], ['dark', { ...LIGHT, ...DARK }]])('meets WCAG AA for text and marks in the %s theme', (_, values) => {
    const failing = PAIRS.map(([fg, bg, min]) => ({ pair: `${fg} on ${bg}`, ratio: Math.round(contrast(values[fg], values[bg]) * 100) / 100, min }))
      .filter(item => item.ratio < item.min);
    expect(failing).toEqual([]);
  });

  it('has no colour literals in component styles or inline styles', () => {
    const sources: Record<string, string> = Object.fromEntries((fs.readdirSync(SRC, { recursive: true }) as string[])
      .map(path => path.split('\\').join('/')).filter(path => /\.(css|ts)$/.test(path) && !path.startsWith('tests/')).map(path => [path, source(path)]));
    const literal = /#[0-9a-f]{3,8}\b|\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch)\(|(?<![\w-])(?:white|black)(?![\w-])/gi;
    const found: string[] = [];
    for (const [path, text] of Object.entries(sources)) {
      if (path.endsWith('.css')) {
        let css = text.replace(/\/\*[\s\S]*?\*\//g, '');
        // The token blocks are the one place colours are written.
        if (path === 'ui/styles.css') css = css.slice(css.indexOf('color-scheme:dark}', css.indexOf(':root[data-theme="dark"]{')));
        if (path === 'controls/theme.css') continue;  // a token file too
        for (const match of css.matchAll(literal)) found.push(`${path}: ${match[0]}`);
      } else if (!['ui/icon-data.ts', 'ui/theme.ts'].includes(path)) {
        for (const match of text.matchAll(/style=\S*?["'`][^"'`]*["'`]|\.style\.[a-zA-Z]+\s*=\s*[^;\n]+/g)) {
          for (const colour of match[0].matchAll(literal)) found.push(`${path}: ${colour[0]}`);
        }
      }
    }
    expect(Object.keys(sources)).toEqual(expect.arrayContaining(['ui/styles.css', 'app/screens.css', 'app/settings.css', 'controls/controls.css', 'app/shell.ts']));
    expect(found).toEqual([]);
  });
  // Controls' theme (controls/theme.css): overrides only, checked over the base tokens.
  describe('the Controls theme', () => {
    const css = source('controls/theme.css').replace(/\/\*[\s\S]*?\*\//g, '');
    const light = tokens(block(css, ':root.ev-controls{'));
    const systemDark = tokens(block(css, '@media (prefers-color-scheme: dark){:root.ev-controls:not([data-theme="light"]){'));
    const dark = tokens(block(css, ':root.ev-controls[data-theme="dark"]{'));
    // Each token's value, with var(...) resolved.
    const theme = (base: Record<string, string>, own: Record<string, string>) => {
      const all: Record<string, string> = { ...base, ...own };
      const resolve = (value: string): string => { const ref = /^var\((--[a-z0-9-]+)\)$/.exec(value.trim()); return ref ? resolve(all[ref[1]]) : value; };
      return Object.fromEntries(Object.entries(all).map(([name, value]) => [name, resolve(value)]));
    };
    const THEMES = { light: theme(LIGHT, light), dark: theme({ ...LIGHT, ...DARK }, { ...light, ...dark }) };
    const SHELL = ['--ctl-shell-bg', '--ctl-shell-bg-2', '--ctl-shell-hover', '--ctl-shell-on'];
    const pairs: Array<[string, string, number]> = [
      ...PAIRS,
      // The graphite strip, rail and change bar.
      ...['--ctl-shell-fg', '--ctl-shell-fg-2', '--ctl-shell-fg-3', '--ctl-signal', '--ctl-shell-amber', '--ctl-shell-rose', '--ctl-shell-green']
        .flatMap(fg => SHELL.map(bg => [fg, bg, 4.5] as [string, string, number])),
      ['--ctl-shell-bg', '--ctl-shell-amber', 4.5], ['--ctl-shell-bg', '--ctl-signal', 4.5],
      ['--ctl-dirty', '--ctl-dirty-bg', 4.5], ['--fg', '--ctl-dirty-bg', 4.5],
    ];

    it('overrides only, with the two dark blocks the same', () => {
      expect(systemDark).toEqual(dark);
      expect(Object.keys(light).filter(name => !name.startsWith('--ctl-') && !(name in LIGHT))).toEqual([]);
      expect(Object.keys(dark).filter(name => !(name in light))).toEqual([]);
      expect(light['--accent']).not.toBe(LIGHT['--accent']);
    });

    it.each(Object.entries(THEMES))('meets WCAG AA in the %s theme, the graphite shell too', (_, values) => {
      const failing = pairs.map(([fg, bg, min]) => ({ pair: `${fg} on ${bg}`, ratio: Math.round(contrast(values[fg], values[bg]) * 100) / 100, min }))
        .filter(item => item.ratio < item.min);
      expect(failing).toEqual([]);
    });
  });
});

describe('the shell', () => {
  it.each<[string, string, string | RegExp]>([
    // The window and the shell never scroll: the view is the one scroll container.
    ['html,body', 'styles', 'height:100%'],
    ['body', 'styles', 'overflow:hidden'],
    ['.app', 'styles', 'grid-template-rows:var(--topbar-h) minmax(0,1fr)'],
    ['.app', 'styles', 'height:100%'],
    ['.app', 'styles', 'overflow:clip'],
    ['.topbar', 'styles', 'grid-column:1/-1'],
    ['.main', 'styles', 'min-height:0'],
    ['.view', 'styles', /flex:1;overflow:auto;min-height:0/],
    ['.nav', 'styles', 'overflow-y:auto'],
    // The top bar's left is as wide as the expanded sidebar, and only as wide as it needs collapsed.
    ['.top-left', 'styles', 'width:calc(var(--sidebar-w) - 16px)'],
    ['.app.collapsed .top-left', 'styles', 'width:auto'],
    // The brand: the 26 px lockup, the 26 px mark hidden until collapsed.
    ['.brand .ev-lockup', 'styles', 'height:26px'],
    ['.brand .ev-logo', 'styles', /display:none;width:26px;height:26px/],
    ['.app.collapsed .brand .ev-lockup', 'styles', 'display:none'],
    ['.app.collapsed .brand .ev-logo', 'styles', 'display:block'],
    // The switcher fills the sidebar's head; the brand there shows only in the drawer.
    ['.side-head .app-switch', 'styles', 'width:100%'],
    ['.side-head .brand', 'styles', 'display:none'],
    ['.app-switch', 'styles', /height:32px;.*border:1px solid var\(--border\);border-radius:var\(--r\)/],
    ['.app-switch', 'styles', 'color:var(--fg)'],
    ['.top-search', 'styles', 'height:32px'],
    ['.side-head .app-switch', 'styles', 'gap:8px;border-radius:var(--r-card);box-shadow:var(--shadow-sm)'],
    ['.side-head .as-text', 'styles', 'flex:1'],
    ['.app.collapsed .side-head .as-tile', 'styles', 'display:none'],
    ['.app.collapsed .side-head .as-text', 'styles', 'display:none'],
    ['.app-switch:hover', 'styles', 'background:var(--side-hover)'],
    ['.app-switch[aria-expanded="true"]', 'styles', 'border-color:var(--border-strong)'],
    ['.app-switch:focus-visible', 'styles', 'outline:2px solid var(--accent)'],
    ['.ws-pop', 'styles', 'min-width:200px'],
    ['.ws-pop', 'styles', 'box-shadow:var(--shadow-md)'],
    ['.nav-menu-btn', 'styles', 'display:none'],
    // List and record pages share one side gutter; measure cards keep the same gap all round.
    ['.doc', 'styles', 'grid-template-columns:minmax(0,1fr) var(--doc-side-w)'],
    ['.doc-main', 'styles', 'padding:22px var(--page-gutter) 96px'],
    ['.ev-list.page', 'screens', 'padding:var(--ev-pad-top) var(--page-gutter) 16px'],
    // Field hints follow the label and wrap under it as one piece; section descriptions read small and muted.
    ['.ff label', 'styles', 'flex-wrap:wrap'],
    ['.ff-hint', 'styles', 'white-space:nowrap'],
    ['.ff-hint.init', 'styles', 'color:var(--fg-4)'],
    ['.ev-more-desc', 'screens', 'font-size:12px'],
    ['.ev-more-desc', 'screens', 'color:var(--fg-3)'],
    // A board card's state icon keeps a list row's 6 px gap before the title.
    ['.card .t>.ev-state-ic', 'styles', 'margin-right:6px'],
    ['.card .t>.ev-state-ic', 'styles', 'vertical-align:-1px'],
    ['.card .t>.ev-state-ic:empty', 'styles', 'display:none'],
  ])('%s (%s.css) has %s', (selector, sheet, wanted) => {
    const declarations = rule(sheet === 'styles' ? STYLES : SCREENS, selector);
    if (typeof wanted === 'string') expect(declarations).toContain(wanted); else expect(declarations).toMatch(wanted);
  });

  it.each<[string, string, string]>([
    ['.as-tile', 'styles', 'width:20px;height:20px;border-radius:6px;display:grid;place-items:center;flex:none'],
    ['.ev-list .sum', 'screens', 'gap:var(--page-gap);margin:0 0 var(--page-gap)'],
    ['.ev-list>.ph:has(+.sum)', 'screens', 'margin-bottom:var(--page-gap)'],
  ])('%s (%s.css) is exactly %s', (selector, sheet, wanted) => {
    expect(rule(sheet === 'styles' ? STYLES : SCREENS, selector)).toBe(wanted);
  });

  it('keeps the flat switcher and brand: no shadow on the switcher, no filter on the mark, no tile styles', () => {
    expect(rule(STYLES, '.app-switch')).not.toContain('box-shadow');
    expect(STYLES).not.toMatch(/ev-logo[^{]*\{[^}]*filter/);
    expect(STYLES).not.toContain('.ws-tile');
    expect(STYLES).toContain('--doc-side-w:370px;');
    expect(STYLES).toMatch(/--page-gutter:12px; --page-gap:8px;/);
    // The Library page has no top bar: one row.
    expect(rule(source('ui/library.css'), '.lib-app')).toContain('grid-template-rows:minmax(0,1fr)');
  });

  it('gives 1220 px and under one column, the menu button, and the lockup in the drawer\'s head', () => {
    const narrow = STYLES.slice(STYLES.indexOf('@media (max-width:1220px){\n  .app,.app.collapsed'));
    for (const wanted of ['.app,.app.collapsed{grid-template-columns:minmax(0,1fr)}', '.nav-menu-btn{display:grid', '.top-left{display:none}',
      '.side-head .brand{display:flex}', '.side-edge{display:none}', '.side-head .brand .ev-lockup{display:block}', '.side-head .brand .ev-logo{display:none}']) {
      expect(narrow).toContain(wanted);
    }
  });

  it('styles the light grey sidebar, the active card\'s marker, the bold titles, the tiles and the guide line', () => {
    expect(STYLES).toContain('.sidebar{background:var(--bg-subtle)}');
    expect(STYLES).toMatch(/\.nav-title\{[^}]*font-weight:700;[^}]*text-transform:uppercase/);
    expect(STYLES).toMatch(/\.nav-tile\{width:24px;height:24px;border-radius:var\(--r\)/);
    expect(STYLES).toMatch(/\.nav-sec-items\{[^}]*border-left:1px solid var\(--border-strong\)/);
    expect(STYLES).toMatch(/\.nav-item\.nav-sc\.active::before\{[^}]*background:var\(--nav-tint/);
    expect(STYLES).toContain('.sidebar .nav-item:hover,.sidebar .nav-sec-h:hover{background:var(--side-hover);color:var(--fg)}');
  });
});

describe('the record page', () => {
  it('keeps the side column in place while the main column scrolls, and makes it a drawer in a narrow frame', () => {
    const side = rule(SCREENS, '.view>.ev-record .doc:not(.no-side)>.doc-side');
    for (const wanted of ['position:sticky', 'top:0', 'overflow-y:auto', 'height:calc(100dvh - var(--topbar-h))']) expect(side).toContain(wanted);
    // The frame's own width decides (page or side panel alike), never a window media query.
    expect(rule(SCREENS, '.doc-narrow:not(.no-side) .ev-side-toggle')).toContain('display:grid');
    expect(rule(SCREENS, '.ev-record .doc.doc-narrow:not(.no-side)>.doc-side')).toMatch(/^position:fixed;top:0;right:0;bottom:0/);
    expect(rule(SCREENS, '.ev-record .doc.doc-narrow.side-open:not(.no-side)>.doc-side')).toContain('transform:none;visibility:visible');
    expect(SCREENS).not.toContain('@media (max-width:980px)');
  });

  it('reads a record in one column under 640 px', () => {
    const css = SCREENS.replace(/\/\*[\s\S]*?\*\//g, '');
    const block = /@media \(max-width:640px\)\{([\s\S]*?)\n\}/.exec(css.slice(css.indexOf('.ev-cards-list')))?.[1] ?? '';
    expect(block).toMatch(/\.doc\[class\] \.ev-cmp-grid \.fs-g[^{]*\{grid-template-columns:minmax\(0,1fr\)\}/);
    expect(block).toMatch(/\.doc\[class\] \.ev-more-row\{grid-template-columns:minmax\(0,1fr\)\}/);
  });

  it('keeps a narrow drag handle for table rows under 480 px instead of hiding it', () => {
    const phone = /@media \(max-width:480px\)\{\.g-exp\{[^}]*\}[^@]*?\}\}/.exec(STYLES)![0];
    expect(phone).toContain('.g-drag{width:12px}');
    expect(phone).not.toContain('.g-drag{display:none}');
  });
});
