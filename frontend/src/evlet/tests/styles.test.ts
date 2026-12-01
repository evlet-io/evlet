// Style rules checked from the CSS sources (Vitest hands CSS imports over empty and jsdom loads no stylesheets):
// letter avatars and tiles keep their own centred box, and focus draws one flat accent border, never a glow.
import { describe, expect, it } from 'vitest';

const node = (globalThis as any).process;
const fs = node.getBuiltinModule('node:fs');
const SRC = `${node.cwd()}/src/evlet/`;
type Rule = { file: string; selector: string; body: string };
const parse = (file: string): Rule[] => [...fs.readFileSync(SRC + file, 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')
  .matchAll(/([^{}@]+)\{([^{}]*)\}/g)].map((m: RegExpMatchArray) => ({ file, selector: m[1].trim(), body: m[2] }));
const allCss = (fs.readdirSync(SRC, { recursive: true }) as string[]).map(p => p.split('\\').join('/'))
  .filter(p => p.endsWith('.css') && !p.startsWith('tests/'));
const rules = allCss.flatMap(parse);
const BOX = /(^|;)\s*(display|width|height|line-height|padding|text-align)\s*:/;

describe('avatar and tile styles', () => {
  it('the components own their box: grid, centred, fixed size, line-height 1', () => {
    const own = (sel: string) => rules.find(r => r.selector === sel)!.body;
    for (const sel of ['.avatar', '.org-mark']) {
      expect(own(sel)).toMatch(/display:inline-grid/);
      expect(own(sel)).toMatch(/place-items:center/);
      expect(own(sel)).toMatch(/width:\d+px/);
      expect(own(sel)).toMatch(/height:\d+px/);
      expect(own(sel)).toMatch(/line-height:1/);
    }
  });

  it('no rule reaches a nested span in the record meta row (the avatar and tile are spans)', () => {
    const reaching = rules.filter(r => r.selector.split(',').some((s: string) => /\.rec-meta\s+(span|\*)\s*$/.test(s.trim())) && BOX.test(r.body));
    expect(reaching.map(r => r.selector)).toEqual([]);
  });

  it('only the component blocks set display, width, height or padding on .avatar and .org-mark', () => {
    const SIZES = /^\.(avatar|org-mark)(\.(sm|lg|xl))?$/;
    const stray = rules.filter(r => r.selector.split(',').some((s: string) => /\.(avatar|org-mark)(\.[\w-]+)*$/.test(s.trim()) && !SIZES.test(s.trim()))
      && /(^|;)\s*(display|width|height|padding|line-height)\s*:/.test(r.body));
    // The settings photo row sizes its own large avatar; that is a deliberate size override.
    expect(stray.map(r => r.selector).filter(s => s !== '.set-photo-row .avatar.xl')).toEqual([]);
  });
});

const FILES = ['ui/styles.css', 'richtext/richtext.css', 'app/screens.css', 'app/settings.css', 'controls/controls.css', 'eva/eva.css'];
const focusable = rules.filter(rule => FILES.includes(rule.file));
const body = (selector: string) => focusable.filter(r => r.selector.split(',').map((s: string) => s.trim()).includes(selector))
  .map(r => r.body).join(';');
// A focused field shows a flat accent border and keeps its resting shadow: no glow around it.
const FLAT = /border-color:var\(--accent\);box-shadow:var\(--shadow-xs\)/;

describe('focus style', () => {
  const focusRules = () => focusable.filter(r => /:focus/.test(r.selector));

  it('no focus rule draws a glow: no spread ring in a light tint, no blur', () => {
    for (const rule of focusRules()) {
      // A box-shadow on focus is the resting shadow, none, or a solid accent edge (no blur, spread at most 2px).
      for (const shadow of rule.body.match(/box-shadow:[^;]+/g) ?? []) {
        expect(shadow, rule.selector).toMatch(/^box-shadow:(none|var\(--shadow-xs\)|(inset )?0 0 0 [12]px var\(--accent\))$/);
      }
    }
  });

  it('fields, link pickers, selects, tags, the rich text frame and search boxes focus with an accent border', () => {
    for (const selector of ['.input:focus', '.in-affix:focus-within', '.in-tags:focus-within', '.in-link.input:focus-visible', '.in-select.input:focus-visible',
      '.rt:focus-within', '.rt-link-in:focus', '.set-search:focus-within', '.eva-compose:focus-within']) expect(body(selector), selector).toMatch(/border-color:var\(--accent\)/);
  });

  it('a field with an error keeps its rose border on focus, without a glow', () => {
    expect(body('.fld.invalid .input:focus')).toMatch(/border-color:var\(--t-rose\);box-shadow:var\(--shadow-xs\)/);
    expect(body('.rt.rt-invalid:focus-within')).toMatch(/border-color:var\(--t-rose\)/);
  });

  it('buttons and other controls keep a solid focus outline', () => {
    expect(body(':focus-visible')).toMatch(/outline:2px solid var\(--accent\)/);
  });

  it('the glow tokens are gone', () => {
    const all = FILES.map(file => fs.readFileSync(SRC + file, 'utf8')).join('\n');
    expect(all).not.toMatch(/--focus-ring|--focus-border|--error-ring/);
  });
});

describe('note composer focus', () => {
  it('the composer draws the same flat focus border as form fields', () => {
    expect(body('.composer:focus-within')).toMatch(FLAT);
    expect(body('.fld .input:focus')).toMatch(FLAT);
    expect(body('.rt:focus-within')).toMatch(FLAT);
  });

  it('the editor inside the composer has no border or ring of its own', () => {
    const inner = body('.composer>.rt:focus-within');
    expect(inner).toMatch(/border:0/);
    expect(inner).toMatch(/box-shadow:none/);
    expect(body('.composer>.rt')).toMatch(/border:0/);
  });

  it('toolbar buttons keep a visible keyboard focus ring', () => {
    expect(body('.rt-tool:focus-visible')).toMatch(/outline:2px solid var\(--accent\)/);
  });
});
