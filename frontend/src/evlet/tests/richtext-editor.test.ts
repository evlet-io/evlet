// The rich text editor: typing, formatting, keyboard, paste, mentions, images, and the rich text field in forms.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cell } from '../reactive';
import { RichTextEditor, type RichTextEditor as Editor, type Person } from '../richtext/editor';
import { caret, pos, type Selection } from '../richtext/model';
import { pointToPos, posToPoint, renderView } from '../richtext/render';
import { cleanup, render } from './ui-helpers';
import { RichTextView, BaseField, displayValue, FieldControl, localField } from '../ui/fields';
import { parseHTML } from '../richtext/html';
import { checkImage, fit, ImageError, prepareImage, type ImageSource } from '../richtext/images';
import { conditionsFor } from '../app/filters';
import { InlineValue } from '../ui/inline';
import { formatValue } from '../ui/kinds';

describe("editor", () => {
  // The rich text editor in the DOM (richtext/editor.ts): every beforeinput type, composition and phone
  // keyboards, selection mapping across renders, undo grouping, shortcuts, paste, the toolbar and phones.
  afterEach(() => { cleanup(); vi.useRealTimers(); });

  function setup(initial: string | null = '<p></p>', options: { disabled?: boolean; maxLength?: number } = {}) {
    const value = cell<string | null>(initial);
    const changes: Array<string | null> = [];
    let editor!: Editor;
    const disabled = cell(Boolean(options.disabled));
    render(() => {
      editor = RichTextEditor({ value: () => value.get(), onChange: next => { changes.push(next); value.set(next); }, label: 'Brief', disabled: () => disabled.get(), maxLength: options.maxLength });
      return editor.element;
    });
    editor.focus();
    return { editor, value, changes, disabled, surface: editor.surface };
  }

  /** Put the DOM selection at model positions (as a user's click would). */
  function select(editor: Editor, anchor: [number, number], head: [number, number] = anchor) {
    const blocks = Array.from(editor.surface.children);
    const [a, ao] = posToPoint(blocks[anchor[0]], anchor[1]);
    const [h, ho] = posToPoint(blocks[head[0]], head[1]);
    window.getSelection()!.setBaseAndExtent(a, ao, h, ho);
    document.dispatchEvent(new Event('selectionchange'));
  }

  function input(editor: Editor, inputType: string, init: Partial<InputEventInit> & { dataTransfer?: DataTransfer | null; cancelable?: boolean } = {}) {
    const event = new InputEvent('beforeinput', { inputType, data: init.data ?? null, bubbles: true, cancelable: init.cancelable ?? true });
    if (init.dataTransfer) Object.defineProperty(event, 'dataTransfer', { value: init.dataTransfer });
    const allowed = editor.surface.dispatchEvent(event);
    return allowed;
  }

  function type(editor: Editor, text: string) { for (const char of text) input(editor, 'insertText', { data: char }); }

  function transfer(data: Record<string, string>): DataTransfer {
    return { getData: (kind: string) => data[kind] ?? '', setData: (kind: string, value: string) => { data[kind] = value; }, types: Object.keys(data) } as unknown as DataTransfer;
  }

  const sel = (editor: Editor): Selection => editor.state().selection;

  describe('the surface', () => {
    it('opens with the caret at the end of the text', () => {
      const { editor } = setup('<p>one</p><p>two</p>');
      expect(editor.state().selection).toEqual(caret(pos(1, 3)));
    });
    it('is an accessible multi-line textbox', () => {
      const { surface } = setup();
      expect(surface.getAttribute('role')).toBe('textbox');
      expect(surface.getAttribute('aria-multiline')).toBe('true');
      expect(surface.getAttribute('aria-label')).toBe('Brief');
      expect(surface.getAttribute('contenteditable')).toBe('true');
    });
    it('renders stored HTML from the model, never as markup', () => {
      const { surface } = setup('<p>a<img src=x onerror="window.hit=1"><script>window.hit=2</script><a href="javascript:x()">b</a></p>');
      expect(surface.innerHTML).not.toMatch(/img|script|javascript|onerror/);
      expect(surface.textContent).toBe('ab');
      expect((window as any).hit).toBeUndefined();
    });
    it('is read only when disabled', () => {
      const { surface, editor, changes } = setup('<p>x</p>', { disabled: true });
      expect(surface.getAttribute('contenteditable')).toBe('false');
      expect(surface.getAttribute('aria-readonly')).toBe('true');
      select(editor, [0, 1]);
      expect(input(editor, 'insertText', { data: 'y' })).toBe(false);
      expect(changes).toEqual([]);
    });
  });

  describe('beforeinput', () => {
    it('cancels typing and applies it to the model', () => {
      const { editor, changes, surface } = setup();
      expect(input(editor, 'insertText', { data: 'H' })).toBe(false);
      type(editor, 'i!');
      expect(changes.at(-1)).toBe('<p>Hi!</p>');
      expect(surface.textContent).toBe('Hi!');
      expect(sel(editor).head).toEqual(pos(0, 3));
    });
    it('keeps the caret in place across renders (selection mapping)', () => {
      const { editor } = setup('<p>ab<strong>cd</strong>ef</p>');
      select(editor, [0, 3]);
      type(editor, 'X');
      const selection = window.getSelection()!;
      expect(pointToPos(editor.surface, selection.focusNode, selection.focusOffset)).toEqual(pos(0, 4));
      expect(editor.state().doc.blocks[0].content).toMatchObject([{ text: 'ab' }, { text: 'cXd', marks: ['strong'] }, { text: 'ef' }]);
    });
    it('replaces a selection, and insertReplacementText (spellcheck, autocorrect) uses its data transfer', () => {
      const { editor, changes } = setup('<p>teh cat</p>');
      select(editor, [0, 0], [0, 3]);
      input(editor, 'insertReplacementText', { dataTransfer: transfer({ 'text/plain': 'the' }) });
      expect(changes.at(-1)).toBe('<p>the cat</p>');
    });
    it('insertParagraph and insertLineBreak', () => {
      const { editor, changes } = setup('<p>ab</p>');
      select(editor, [0, 1]);
      input(editor, 'insertParagraph');
      expect(changes.at(-1)).toBe('<p>a</p><p>b</p>');
      input(editor, 'insertLineBreak');
      expect(changes.at(-1)).toBe('<p>a</p><p><br>b</p>');
    });
    it('every delete type', () => {
      const { editor, changes } = setup('<p>one two three</p><p>next</p>');
      select(editor, [0, 13]);
      input(editor, 'deleteContentBackward');
      expect(changes.at(-1)).toBe('<p>one two thre</p><p>next</p>');
      input(editor, 'deleteWordBackward');
      expect(changes.at(-1)).toBe('<p>one two&nbsp;</p><p>next</p>');
      select(editor, [0, 0]);
      input(editor, 'deleteWordForward');
      expect(changes.at(-1)).toBe('<p>&nbsp;two&nbsp;</p><p>next</p>');
      input(editor, 'deleteContentForward');
      expect(changes.at(-1)).toBe('<p>two&nbsp;</p><p>next</p>');
      select(editor, [0, 4]);
      input(editor, 'deleteContentForward');
      expect(changes.at(-1)).toBe('<p>two next</p>');
      input(editor, 'deleteSoftLineBackward');
      expect(changes.at(-1)).toBe('<p>next</p>');
      input(editor, 'deleteHardLineForward');
      expect(changes.at(-1)).toBe(null);
      for (const kind of ['deleteSoftLineForward', 'deleteHardLineBackward', 'deleteByCut', 'deleteContent', 'deleteByDrag', 'deleteEntireSoftLine']) {
        expect(input(editor, kind)).toBe(false);
      }
    });
    it('deleteByCut and deleteContent remove the selection', () => {
      const { editor, changes } = setup('<p>abcdef</p>');
      select(editor, [0, 1], [0, 3]);
      input(editor, 'deleteByCut');
      expect(changes.at(-1)).toBe('<p>adef</p>');
      select(editor, [0, 0], [0, 1]);
      input(editor, 'deleteContent');
      expect(changes.at(-1)).toBe('<p>def</p>');
    });
    it('format and history input types', () => {
      const { editor, changes } = setup('<p>word</p>');
      select(editor, [0, 0], [0, 4]);
      input(editor, 'formatBold');
      expect(changes.at(-1)).toBe('<p><strong>word</strong></p>');
      input(editor, 'formatItalic'); input(editor, 'formatUnderline'); input(editor, 'formatStrikeThrough');
      expect(changes.at(-1)).toBe('<p><strong><em><u><s>word</s></u></em></strong></p>');
      input(editor, 'historyUndo');
      expect(changes.at(-1)).toBe('<p><strong><em><u>word</u></em></strong></p>');
      input(editor, 'historyRedo');
      expect(changes.at(-1)).toBe('<p><strong><em><u><s>word</s></u></em></strong></p>');
    });
    it('insertLink, insertFromPaste, insertFromDrop and insertFromYank', () => {
      const { editor, changes } = setup('<p>docs</p>');
      select(editor, [0, 0], [0, 4]);
      input(editor, 'insertLink', { data: 'evlet.io' });
      expect(changes.at(-1)).toBe('<p><a href="https://evlet.io">docs</a></p>');
      select(editor, [0, 4]);
      input(editor, 'insertFromPaste', { dataTransfer: transfer({ 'text/html': '<b>!</b>', 'text/plain': '!' }) });
      expect(changes.at(-1)).toBe('<p><a href="https://evlet.io">docs</a><strong>!</strong></p>');
      input(editor, 'insertFromDrop', { dataTransfer: transfer({ 'text/plain': '?' }) });
      input(editor, 'insertFromYank', { dataTransfer: transfer({ 'text/plain': '.' }) });
      expect(changes.at(-1)).toBe('<p><a href="https://evlet.io">docs</a><strong>!</strong>?.</p>');
    });
    it('cancels input types it does not know, so the DOM never drifts', () => {
      const { editor, changes } = setup('<p>a</p>');
      expect(input(editor, 'formatJustifyCenter')).toBe(false);
      expect(input(editor, 'formatFontColor')).toBe(false);
      expect(changes).toEqual([]);
    });
  });

  describe('composition and phone keyboards', () => {
    it('lets the IME edit the text node and reads it back at compositionend', () => {
      const { editor, changes, surface } = setup('<p>ka</p>');
      select(editor, [0, 2]);
      surface.dispatchEvent(new CompositionEvent('compositionstart', { data: '' }));
      // The browser edits the text node itself while composing; the editor does not render.
      const node = surface.querySelector('p')!.firstChild as Text;
      expect(input(editor, 'insertCompositionText', { data: 'ん', cancelable: false })).toBe(true);
      node.data = 'kaん';
      surface.dispatchEvent(new InputEvent('input', { inputType: 'insertCompositionText', data: 'ん', isComposing: true }));
      expect(changes).toEqual([]);
      node.data = 'ka日本';
      window.getSelection()!.collapse(node, 4);
      surface.dispatchEvent(new CompositionEvent('compositionend', { data: '日本' }));
      expect(changes.at(-1)).toBe('<p>ka日本</p>');
      expect(sel(editor).head).toEqual(pos(0, 4));
      // Our own nodes replace the browser's.
      expect(surface.querySelector('p')!.textContent).toBe('ka日本');
    });
    it('keeps marks when a composition happens inside bold text', () => {
      const { editor, surface } = setup('<p><strong>ab</strong></p>');
      select(editor, [0, 1]);
      surface.dispatchEvent(new CompositionEvent('compositionstart'));
      (surface.querySelector('strong')!.firstChild as Text).data = 'aéb';
      surface.dispatchEvent(new CompositionEvent('compositionend'));
      expect(editor.state().doc.blocks[0].content).toMatchObject([{ text: 'aéb', marks: ['strong'] }]);
    });
    it('reconciles uncancellable Android input (autocorrect, replacement) from the DOM', () => {
      const { editor, changes, surface } = setup('<p>helo world</p>');
      select(editor, [0, 4]);
      expect(input(editor, 'insertText', { data: 'l', cancelable: false })).toBe(true);
      (surface.querySelector('p')!.firstChild as Text).data = 'hello world';
      window.getSelection()!.collapse(surface.querySelector('p')!.firstChild!, 5);
      surface.dispatchEvent(new InputEvent('input', { inputType: 'insertText', data: 'l' }));
      expect(changes.at(-1)).toBe('<p>hello world</p>');
      expect(sel(editor).head).toEqual(pos(0, 5));
    });
    it('reads the whole surface back when the browser split a block itself', () => {
      const { editor, changes, surface } = setup('<h2>Title</h2><p>body</p>');
      const extra = document.createElement('div');
      extra.textContent = 'made by the browser';
      surface.insertBefore(extra, surface.children[1]);
      surface.dispatchEvent(new InputEvent('input', { inputType: 'insertParagraph' }));
      expect(changes.at(-1)).toBe('<h2>Title</h2><p>made by the browser</p><p>body</p>');
      expect(surface.children[1].tagName).toBe('P');
      expect(editor.state().doc.blocks).toHaveLength(3);
    });
  });

  describe('undo', () => {
    it('groups a typing burst, and a new word starts a new step', () => {
      const { editor, changes } = setup();
      type(editor, 'one two');
      input(editor, 'historyUndo');
      expect(changes.at(-1)).toBe('<p>one&nbsp;</p>');
      input(editor, 'historyUndo');
      expect(changes.at(-1)).toBe(null);
      input(editor, 'historyRedo');
      input(editor, 'historyRedo');
      expect(changes.at(-1)).toBe('<p>one two</p>');
    });
    it('a pause starts a new step', () => {
      vi.useFakeTimers();
      const { editor, changes } = setup();
      type(editor, 'ab');
      vi.advanceTimersByTime(1500);
      type(editor, 'cd');
      input(editor, 'historyUndo');
      expect(changes.at(-1)).toBe('<p>ab</p>');
    });
    it('moving the caret starts a new step', () => {
      const { editor, changes } = setup('<p>xy</p>');
      select(editor, [0, 2]);
      type(editor, 'a');
      select(editor, [0, 0]);
      type(editor, 'b');
      input(editor, 'historyUndo');
      expect(changes.at(-1)).toBe('<p>xya</p>');
    });
    it('Backspace right after an input rule gives the typed text back', () => {
      const { editor, changes } = setup();
      type(editor, '- ');
      expect(changes.at(-1)).toBe(null);
      expect(editor.state().doc.blocks[0]).toMatchObject({ type: 'item', list: 'bullet' });
      input(editor, 'deleteContentBackward');
      expect(changes.at(-1)).toBe('<p>-&nbsp;</p>');
    });
    it('Ctrl+Z after an input rule keeps the typed characters', () => {
      const { editor, changes } = setup();
      type(editor, '## ');
      expect(editor.state().doc.blocks[0]).toMatchObject({ type: 'heading', level: 2 });
      editor.surface.dispatchEvent(new KeyboardEvent('keydown', { key: 'z', ctrlKey: true, metaKey: true, bubbles: true, cancelable: true }));
      expect(changes.at(-1)).toBe('<p>##&nbsp;</p>');
    });
  });

  describe('keys', () => {
    const key = (editor: Editor, init: KeyboardEventInit) => editor.surface.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init }));
    // jsdom reports no platform, so Ctrl is the modifier; set both to cover Mac and others.
    const mod = { ctrlKey: true, metaKey: true };
    it('Ctrl or Cmd with B, I and U toggle marks, at a caret for the next typing', () => {
      const { editor, changes } = setup('<p>x</p>');
      select(editor, [0, 1]);
      key(editor, { key: 'b', ...mod });
      type(editor, 'y');
      key(editor, { key: 'b', ...mod });
      key(editor, { key: 'i', ...mod });
      type(editor, 'z');
      expect(changes.at(-1)).toBe('<p>x<strong>y</strong><em>z</em></p>');
      select(editor, [0, 0], [0, 3]);
      key(editor, { key: 'u', ...mod });
      // Marks nest in one canonical order (bold outside underline), so the underline splits.
      expect(changes.at(-1)).toBe('<p><u>x</u><strong><u>y</u></strong><em><u>z</u></em></p>');
    });
    it('announces formatting changes', () => {
      const { editor } = setup('<p>x</p>');
      vi.useFakeTimers();
      select(editor, [0, 0], [0, 1]);
      key(editor, { key: 'b', ...mod });
      vi.advanceTimersByTime(50);
      expect(editor.element.querySelector('.rt-sr')!.textContent).toBe('Bold on');
    });
    it('Shift+Ctrl+7 and 8 make lists', () => {
      const { editor, changes } = setup('<p>a</p>');
      select(editor, [0, 0]);
      key(editor, { key: '&', code: 'Digit7', shiftKey: true, ...mod });
      expect(changes.at(-1)).toBe('<ol><li>a</li></ol>');
      key(editor, { key: '*', code: 'Digit8', shiftKey: true, ...mod });
      expect(changes.at(-1)).toBe('<ul><li>a</li></ul>');
    });
    it('Tab indents in a list and leaves the editor elsewhere', () => {
      const { editor, changes } = setup('<p>p</p><ul><li>a</li><li>b</li></ul>');
      select(editor, [2, 0]);
      expect(key(editor, { key: 'Tab' })).toBe(false);
      expect(changes.at(-1)).toBe('<p>p</p><ul><li>a<ul><li>b</li></ul></li></ul>');
      expect(key(editor, { key: 'Tab', shiftKey: true })).toBe(false);
      expect(changes.at(-1)).toBe('<p>p</p><ul><li>a</li><li>b</li></ul>');
      select(editor, [0, 0]);
      expect(key(editor, { key: 'Tab' })).toBe(true); // not prevented: focus moves on
    });
    it('Ctrl+Enter is left for the form (save), not a new line', () => {
      const { editor, changes } = setup('<p>a</p>');
      expect(key(editor, { key: 'Enter', ...mod })).toBe(false);
      expect(changes).toEqual([]);
    });
    it('Ctrl+K opens the link dialog, which refuses unsafe links and links the selection', async () => {
      const { editor, changes } = setup('<p>docs</p>');
      select(editor, [0, 0], [0, 4]);
      const palette = vi.fn();
      document.addEventListener('keydown', palette);
      key(editor, { key: 'k', ...mod });
      document.removeEventListener('keydown', palette);
      expect(palette).not.toHaveBeenCalled(); // the app's command palette does not open
      const field = document.querySelector<HTMLInputElement>('.rt-link-in')!;
      expect(field).toBeTruthy();
      field.value = 'javascript:alert(1)';
      document.querySelector<HTMLFormElement>('.rt-link')!.dispatchEvent(new Event('submit', { cancelable: true }));
      expect(document.querySelector('.rt-link .err')!.textContent).toMatch(/web address/);
      field.value = 'evlet.io';
      document.querySelector<HTMLFormElement>('.rt-link')!.dispatchEvent(new Event('submit', { cancelable: true }));
      expect(changes.at(-1)).toBe('<p><a href="https://evlet.io">docs</a></p>');
      // Typing carries on after the link, not over it and not inside it.
      type(editor, '!');
      expect(changes.at(-1)).toBe('<p><a href="https://evlet.io">docs</a>!</p>');
    });
  });

  describe('paste and copy', () => {
    const paste = (editor: Editor, data: Record<string, string>) => {
      const event = new Event('paste', { bubbles: true, cancelable: true });
      Object.defineProperty(event, 'clipboardData', { value: transfer(data) });
      editor.surface.dispatchEvent(event);
      return event;
    };
    it('pastes cleaned HTML at the caret', () => {
      const { editor, changes } = setup('<p>[]</p>');
      select(editor, [0, 1]);
      const event = paste(editor, { 'text/html': '<p style="color:red" class="x">one <script>x</script><b>two</b></p><h1 onclick="x">three</h1>', 'text/plain': 'one two three' });
      expect(event.defaultPrevented).toBe(true);
      expect(changes.at(-1)).toBe('<p>[one <strong>two</strong></p><h2>three]</h2>');
    });
    it('pastes plain text with paragraphs and links', () => {
      const { editor, changes } = setup();
      paste(editor, { 'text/plain': 'a\nb\n\nhttps://evlet.io' });
      expect(changes.at(-1)).toBe('<p>a<br>b</p><p><a href="https://evlet.io">https://evlet.io</a></p>');
    });
    it('a web address pasted over a selection links it', () => {
      const { editor, changes } = setup('<p>docs</p>');
      select(editor, [0, 0], [0, 4]);
      paste(editor, { 'text/plain': 'https://evlet.io/docs' });
      expect(changes.at(-1)).toBe('<p><a href="https://evlet.io/docs">docs</a></p>');
    });
    it('pastes into a code block as plain text', () => {
      const { editor, changes } = setup('<pre><code>x</code></pre>');
      select(editor, [0, 1]);
      paste(editor, { 'text/html': '<b>y</b>', 'text/plain': '\ny' });
      expect(changes.at(-1)).toBe('<pre><code>x\ny</code></pre>');
    });
    it('copies canonical HTML and plain text, and cut deletes', () => {
      const { editor, changes } = setup('<p>a<strong>bc</strong></p><h2>de</h2>');
      select(editor, [0, 1], [1, 1]);
      const data: Record<string, string> = {};
      const event = new Event('cut', { bubbles: true, cancelable: true });
      Object.defineProperty(event, 'clipboardData', { value: transfer(data) });
      editor.surface.dispatchEvent(event);
      expect(data['text/html']).toBe('<p><strong>bc</strong></p><h2>d</h2>');
      expect(data['text/plain']).toBe('bc\nd');
      expect(changes.at(-1)).toBe('<p>ae</p>');
    });
  });

  describe('the toolbar', () => {
    it('is one Tab stop; the arrow keys move between buttons', () => {
      const { editor } = setup();
      const toolbar = editor.element.querySelector<HTMLElement>('[role="toolbar"]')!;
      const buttons = Array.from(toolbar.querySelectorAll<HTMLButtonElement>('button'));
      expect(buttons.filter(button => button.tabIndex === 0)).toHaveLength(1);
      buttons[0].focus();
      toolbar.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
      expect(document.activeElement).toBe(buttons[1]);
      expect(buttons[1].tabIndex).toBe(0);
      expect(buttons[0].tabIndex).toBe(-1);
      toolbar.dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true }));
      // Undo and Redo are disabled with nothing to undo, and skipped.
      expect(document.activeElement).toBe(buttons.filter(button => !button.disabled).at(-1));
      toolbar.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
      expect(document.activeElement).toBe(buttons[0]);
    });
    it('shows what is on, and its buttons format the selection', () => {
      const { editor, changes } = setup('<p>word</p>');
      const button = (label: string) => editor.element.querySelector<HTMLButtonElement>(`[role="toolbar"] button[aria-label^="${label}"]`)!;
      select(editor, [0, 0], [0, 4]);
      button('Bold').click();
      expect(changes.at(-1)).toBe('<p><strong>word</strong></p>');
      expect(button('Bold').getAttribute('aria-pressed')).toBe('true');
      button('Heading').click();
      expect(changes.at(-1)).toBe('<h2><strong>word</strong></h2>');
      expect(button('Heading').getAttribute('aria-pressed')).toBe('true');
      button('Checklist').click();
      expect(changes.at(-1)).toBe('<ul data-type="checklist"><li><strong>word</strong></li></ul>');
      button('Divider').click();
      expect(editor.state().doc.blocks.some(block => block.type === 'rule')).toBe(true);
      button('Undo').click();
      expect(changes.at(-1)).toBe('<ul data-type="checklist"><li><strong>word</strong></li></ul>');
    });
    it('ticks a checklist item with its box', () => {
      const { editor, changes } = setup('<ul data-type="checklist"><li>task</li></ul>');
      const box = editor.surface.querySelector('.rt-check')!;
      expect(box.getAttribute('role')).toBe('checkbox');
      box.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }));
      expect(changes.at(-1)).toBe('<ul data-type="checklist"><li data-checked="true">task</li></ul>');
      expect(editor.surface.querySelector('.rt-check')!.getAttribute('aria-checked')).toBe('true');
    });
    it('numbers ordered lists per level', () => {
      const { surface } = setup('<ol><li>a<ol><li>b</li><li>c</li></ol></li><li>d</li></ol><p>x</p><ol><li>e</li></ol>');
      expect(Array.from(surface.querySelectorAll<HTMLElement>('.rt-li')).map(item => item.dataset.marker)).toEqual(['1.', '1.', '2.', '2.', '1.']);
    });
  });

  describe('phones', () => {
    it('puts the toolbar above the on-screen keyboard at phone width', () => {
      const media = window.matchMedia;
      window.matchMedia = ((query: string) => ({ matches: query.includes('coarse'), media: query, addEventListener() {}, removeEventListener() {} })) as any;
      const width = window.innerWidth, height = window.innerHeight;
      Object.defineProperty(window, 'innerWidth', { value: 375, configurable: true });
      Object.defineProperty(window, 'visualViewport', { value: Object.assign(new EventTarget(), { height: 400, offsetTop: 0 }), configurable: true });
      Object.defineProperty(window, 'innerHeight', { value: 700, configurable: true });
      try {
        const { editor } = setup();
        editor.surface.blur();
        editor.surface.focus();
        editor.surface.dispatchEvent(new FocusEvent('focus'));
        expect(editor.element.classList.contains('rt-phone')).toBe(true);
        expect(editor.element.style.getPropertyValue('--rt-keyboard')).toBe('300px');
        editor.surface.dispatchEvent(new FocusEvent('blur'));
        expect(editor.element.classList.contains('rt-phone')).toBe(false);
      } finally {
        window.matchMedia = media;
        Object.defineProperty(window, 'innerWidth', { value: width, configurable: true });
        Object.defineProperty(window, 'innerHeight', { value: height, configurable: true });
        delete (window as { visualViewport?: unknown }).visualViewport;
      }
    });
  });

  describe('outside changes', () => {
    it('a new value from outside replaces the document; its own echo does not', () => {
      const { editor, value, changes, surface } = setup('<p>a</p>');
      select(editor, [0, 1]);
      type(editor, 'b');
      expect(changes).toEqual(['<p>ab</p>']);
      value.set('<p>ab</p>');
      expect(editor.state().selection.head).toEqual(pos(0, 2));
      value.set('<h2>reloaded</h2>');
      expect(surface.textContent).toBe('reloaded');
      expect(editor.state().selection).toEqual(caret(pos(0, 8)));
    });
    it('counts text against the limit', () => {
      const { editor } = setup('<p>' + 'x'.repeat(90) + '</p>', { maxLength: 100 });
      const count = editor.element.querySelector<HTMLElement>('.rt-count')!;
      expect(count.hidden).toBe(false);
      expect(count.textContent).toBe('90 / 100');
    });
  });

  describe('shortcuts through the phone path', () => {
    it('a space a phone keyboard commits by itself still applies a Markdown shortcut', () => {
      const { editor, surface } = setup('<p>-</p>');
      select(editor, [0, 1]);
      const node = surface.querySelector('p')!.firstChild as Text;
      input(editor, 'insertText', { data: ' ', cancelable: false });
      node.data = '- ';
      window.getSelection()!.collapse(node, 2);
      surface.dispatchEvent(new InputEvent('input', { inputType: 'insertText', data: ' ' }));
      expect(editor.state().doc.blocks[0]).toMatchObject({ type: 'item', list: 'bullet' });
    });
  });
});

describe("mentions", () => {
  // Mentions in the activity composer (richtext/editor.ts with mentions, app/composer.ts): the @ picker
  // by keyboard and touch, storage as a mention node, the current name on display and the warning for
  // someone who cannot open the record. The notification centre is in notifications.test.ts.
  afterEach(() => { cleanup(); vi.useRealTimers(); });

  const PEOPLE: Person[] = [
    { id: '2', name: 'Priya Nair', username: 'priya', can_read: false },
    { id: '3', name: 'Omar Farouk', username: 'omar', can_read: true },
  ];

  function setup(initial: string | null = null) {
    vi.useFakeTimers();
    const value = cell<string | null>(initial);
    const changes: Array<string | null> = [];
    const search = vi.fn(async (query: string) => PEOPLE.filter(person => `${person.name} ${person.username}`.toLowerCase().includes(query.toLowerCase())));
    let editor!: Editor;
    render(() => {
      editor = RichTextEditor({ value: () => value.get(), onChange: next => { changes.push(next); value.set(next); }, label: 'Note',
        mentions: { search, name: id => ({ '3': 'Omar F.' } as Record<string, string>)[id] } });
      return editor.element;
    });
    editor.focus();
    return { editor, changes, search };
  }

  const type = (editor: Editor, text: string) => { for (const char of text) editor.surface.dispatchEvent(new InputEvent('beforeinput', { inputType: 'insertText', data: char, bubbles: true, cancelable: true })); };
  const key = (editor: Editor, name: string) => editor.surface.dispatchEvent(new KeyboardEvent('keydown', { key: name, bubbles: true, cancelable: true }));
  async function settle() { await vi.advanceTimersByTimeAsync(200); }
  const options = (editor: Editor) => Array.from(editor.element.querySelectorAll<HTMLElement>('.rt-mentions [role="option"]'));

  describe('the @ picker', () => {
    it('opens on @, searches by name and username, and mentions by keyboard', async () => {
      const { editor, changes, search } = setup();
      type(editor, 'Ask @om');
      await settle();
      expect(search).toHaveBeenLastCalledWith('om');
      expect(options(editor).map(option => option.querySelector('.rt-person-name')!.textContent)).toEqual(['Omar Farouk']);
      key(editor, 'Enter');
      // Stored as a mention node; Enter did not start a new paragraph.
      expect(changes.at(-1)).toBe('<p>Ask <span data-mention="3">Omar Farouk</span>&nbsp;</p>');
      expect(editor.element.querySelector('.rt-mentions')!.hasAttribute('hidden')).toBe(true);
      // On the surface it reads as @Name (current name) and is one position wide.
      expect(editor.surface.querySelector('.rt-mention')!.textContent).toBe('@Omar F.');
      type(editor, 'x');
      expect(changes.at(-1)).toBe('<p>Ask <span data-mention="3">Omar Farouk</span> x</p>');
    });
    it('moves with the arrow keys, picks by touch, and closes on Escape without leaving the form', async () => {
      const { editor, changes } = setup();
      type(editor, '@');
      await settle();
      expect(options(editor)).toHaveLength(2);
      key(editor, 'ArrowDown');
      expect(options(editor)[1].getAttribute('aria-selected')).toBe('true');
      const escape = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
      const outer = vi.fn();
      editor.element.parentElement!.addEventListener('keydown', outer);
      editor.surface.dispatchEvent(escape);
      expect(outer).not.toHaveBeenCalled();
      expect(editor.element.querySelector('.rt-mentions')!.hasAttribute('hidden')).toBe(true);
      type(editor, 'p');
      await settle();
      options(editor)[0].dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(changes.at(-1)).toBe('<p><span data-mention="2">Priya Nair</span>&nbsp;</p>');
    });
    it('warns while composing when the person cannot open the record', async () => {
      const { editor } = setup();
      type(editor, '@pri');
      await settle();
      expect(options(editor)[0].querySelector('.rt-person-warn')!.textContent).toBe("Can't open this record");
      key(editor, 'Enter');
      expect(editor.element.querySelector('.rt-warn')!.textContent).toContain("Priya Nair can't open this record");
    });
    it('does not open in the middle of a word (an email address)', async () => {
      const { editor, search } = setup();
      type(editor, 'mail me@x');
      await settle();
      expect(search).not.toHaveBeenCalled();
    });
    it('Backspace after a mention removes it whole', async () => {
      const { editor, changes } = setup('<p>Hi <span data-mention="3">Omar</span></p>');
      editor.surface.dispatchEvent(new InputEvent('beforeinput', { inputType: 'deleteContentBackward', bubbles: true, cancelable: true }));
      expect(changes.at(-1)).toBe('<p>Hi&nbsp;</p>');
    });
  });

  describe('showing mentions', () => {
    it('re-renders with the current name; a field without mentions shows plain text', () => {
      const view = RichTextView('<p>Thanks <span data-mention="3">Omar</span></p>', { mentions: id => id === '3' ? 'Omar Farouk' : undefined });
      expect(view.querySelector('.rt-mention')!.textContent).toBe('@Omar Farouk');
      const fallback = RichTextView('<p><span data-mention="9">Old name</span></p>', { mentions: () => undefined });
      expect(fallback.textContent).toBe('@Old name');
      expect(RichTextView('<p><span data-mention="3">Omar</span></p>').querySelector('.rt-mention')).toBeNull();
    });
  });

  describe('the compact toolbar', () => {
    const labels = (editor: Editor) => Array.from(editor.element.querySelectorAll('.rt-toolbar .rt-tool')).map(tool => tool.getAttribute('aria-label')!.replace(/ \(.*\)$/, ''));

    it('shows bold, italic, bulleted list, link and, with mentions, Mention; full stays the default', () => {
      const value = cell<string | null>(null);
      let compact!: Editor, plain!: Editor, full!: Editor;
      render(() => {
        compact = RichTextEditor({ value: () => value.get(), onChange: () => {}, label: 'Note', toolbar: 'compact', mentions: { search: async () => PEOPLE } });
        plain = RichTextEditor({ value: () => null, onChange: () => {}, label: 'Brief', toolbar: 'compact' });
        full = RichTextEditor({ value: () => null, onChange: () => {}, label: 'Body' });
        return [compact.element, plain.element, full.element];
      });
      expect(labels(compact)).toEqual(['Bold', 'Italic', 'Bulleted list', 'Link', 'Mention']);
      expect(compact.element.querySelector('.rt-toolbar')!.classList.contains('rt-toolbar-compact')).toBe(true);
      expect(compact.element.querySelectorAll('.rt-toolbar .rt-sep')).toHaveLength(0);
      expect(labels(plain)).toEqual(['Bold', 'Italic', 'Bulleted list', 'Link']);
      expect(labels(full)).toEqual(expect.arrayContaining(['Underline', 'Heading', 'Numbered list', 'Quote', 'Undo', 'Redo']));
      expect(full.element.querySelector('.rt-toolbar')!.classList.contains('rt-toolbar-compact')).toBe(false);
    });

    it('Mention types @ (after a space) and opens the people picker; keys still format', async () => {
      vi.useFakeTimers();
      const value = cell<string | null>(null);
      const changes: Array<string | null> = [];
      let editor!: Editor;
      render(() => {
        editor = RichTextEditor({ value: () => value.get(), onChange: next => { changes.push(next); value.set(next); }, label: 'Note', toolbar: 'compact', mentions: { search: async () => PEOPLE } });
        return editor.element;
      });
      editor.focus();
      type(editor, 'Ask');
      (Array.from(editor.element.querySelectorAll<HTMLButtonElement>('.rt-tool')).find(tool => tool.getAttribute('aria-label') === 'Mention'))!.click();
      expect(changes.at(-1)).toBe('<p>Ask @</p>');
      await settle();
      expect(options(editor)).toHaveLength(2);
      key(editor, 'Enter');
      expect(changes.at(-1)).toBe('<p>Ask <span data-mention="2">Priya Nair</span>&nbsp;</p>');
    });
  });

  describe('the activity composer', () => {
    it('passes its toolbar choice to the editor', async () => {
      const { NoteComposer } = await import('../app/composer');
      let slim!: HTMLElement, wide!: HTMLElement;
      render(() => {
        const api = { mentionable: async () => [], addRichNote: async () => {} } as any;
        slim = NoteComposer({ api, model: 'project', id: '1', toolbar: 'compact', onAdded: () => {}, onError: () => {} });
        wide = NoteComposer({ api, model: 'project', id: '1', onAdded: () => {}, onError: () => {} });
        return [slim, wide];
      });
      expect(slim.querySelector('.rt-toolbar-compact')).not.toBeNull();
      expect(wide.querySelector('.rt-toolbar-compact')).toBeNull();
    });
  });
});

describe("images", () => {
  // Images in the rich text editor: type checks (SVG refused), downscaling, upload placeholders with
  // progress, the image tools, undo after an upload, and copy and paste between records (re-upload).
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  const flush = () => new Promise(resolve => setTimeout(resolve, 0));
  const png = (name = 'shot.png') => new File([new Uint8Array([0x89, 0x50, 0x4e, 0x47])], name, { type: 'image/png' });

  function source(overrides: Partial<ImageSource> = {}) {
    let next = 40;
    const uploads: Array<{ name: string; progress: (fraction: number) => void; resolve: (id: string) => void; reject: (error: Error) => void }> = [];
    const images: ImageSource = {
      url: id => `/api/note/01abc/attachments/${id}`,
      key: () => 'note/01abc/attachments',
      copy: vi.fn(async () => new Blob([new Uint8Array([1, 2])], { type: 'image/png' })),
      upload: (file, name, progress) => new Promise((resolve, reject) => uploads.push({ name, progress, resolve, reject })),
      ...overrides,
    };
    return { images, uploads, id: () => String(next++) };
  }

  function setup(initial = '<p>Hi</p>', images?: ImageSource) {
    const value = cell<string | null>(initial);
    const changes: Array<string | null> = [];
    let editor!: Editor;
    render(() => {
      editor = RichTextEditor({ value: () => value.get(), onChange: next => { changes.push(next); value.set(next); }, label: 'Body', images });
      return editor.element;
    });
    editor.focus();
    return { editor, changes };
  }

  function paste(editor: Editor, data: { files?: File[]; html?: string; text?: string }) {
    const event = new Event('paste', { bubbles: true, cancelable: true });
    Object.defineProperty(event, 'clipboardData', { value: {
      files: data.files ?? [], getData: (kind: string) => kind === 'text/html' ? data.html ?? '' : kind === 'text/plain' ? data.text ?? '' : '',
    } });
    editor.surface.dispatchEvent(event);
  }

  describe('checking and preparing images', () => {
    it('takes PNG, JPEG, GIF and WebP and refuses SVG', () => {
      expect(() => checkImage(png())).not.toThrow();
      expect(() => checkImage(new File(['<svg/>'], 'logo.svg', { type: 'image/svg+xml' }))).toThrow(/SVG/);
      expect(() => checkImage(new File(['<svg/>'], 'logo.svg', { type: '' }))).toThrow(ImageError);
      expect(() => checkImage(new File(['x'], 'a.bmp', { type: 'image/bmp' }))).toThrow(/PNG, JPEG, GIF or WebP/);
    });
    it('fits the long side into 2000 px', () => {
      expect(fit(4000, 3000)).toEqual({ width: 2000, height: 1500, scaled: true });
      expect(fit(1200, 3600)).toEqual({ width: 667, height: 2000, scaled: true });
      expect(fit(800, 600)).toEqual({ width: 800, height: 600, scaled: false });
    });
    it('sends the file as it is when the browser cannot decode images', async () => {
      const file = png();
      expect(await prepareImage(file)).toEqual({ blob: file, name: 'shot.png' });
    });
    it('downscales and re-encodes as WebP, keeping transparency', async () => {
      const drawn: number[][] = [];
      vi.stubGlobal('createImageBitmap', vi.fn(async () => ({ width: 4000, height: 3000, close() {} })));
      vi.stubGlobal('OffscreenCanvas', class {
        constructor(public width: number, public height: number) {}
        getContext() { return { drawImage: (_: unknown, x: number, y: number, w: number, h: number) => drawn.push([w, h]), getImageData: () => ({ data: new Uint8ClampedArray([0, 0, 0, 0]) }) }; }
        convertToBlob(options: { type: string }) { return Promise.resolve(new Blob([new Uint8Array(10)], { type: options.type })); }
      });
      const prepared = await prepareImage(new File([new Uint8Array(5000)], 'photo.png', { type: 'image/png' }));
      expect(drawn).toEqual([[2000, 1500]]);
      expect(prepared.name).toBe('photo.webp');
      expect(prepared.blob.type).toBe('image/webp');
    });
    it('uses PNG for a transparent image when the browser cannot write WebP, JPEG otherwise', async () => {
      const encoded: string[] = [];
      const canvas = (alpha: number) => class {
        constructor(public width: number, public height: number) {}
        getContext() { return { drawImage() {}, getImageData: () => ({ data: new Uint8ClampedArray([0, 0, 0, alpha]) }) }; }
        convertToBlob(options: { type: string }) { encoded.push(options.type); return Promise.resolve(new Blob([new Uint8Array(10)], { type: options.type === 'image/webp' ? 'image/png' : options.type })); }
      };
      vi.stubGlobal('createImageBitmap', vi.fn(async () => ({ width: 3000, height: 100, close() {} })));
      vi.stubGlobal('OffscreenCanvas', canvas(0));
      expect((await prepareImage(new File([new Uint8Array(50)], 'a.png', { type: 'image/png' }))).name).toBe('a.png');
      vi.stubGlobal('OffscreenCanvas', canvas(255));
      expect((await prepareImage(new File([new Uint8Array(50)], 'b.jpg', { type: 'image/jpeg' }))).name).toBe('b.jpg');
      expect(encoded).toEqual(['image/webp', 'image/png', 'image/webp', 'image/jpeg']);
    });
  });

  describe('images in the editor', () => {
    it('has an Image button only where images can go', () => {
      expect(setup().editor.element.querySelector('[aria-label="Image"]')).toBeNull();
      cleanup();
      expect(setup('<p></p>', source().images).editor.element.querySelector('[aria-label="Image"]')).not.toBeNull();
    });
    it('pastes an image file in place with a progress placeholder, then stores only its attachment id', async () => {
      const { images, uploads } = source();
      const { editor, changes } = setup('<p>Hi</p>', images);
      paste(editor, { files: [png()] });
      expect(editor.surface.querySelector('.rt-pending progress')).not.toBeNull();
      // A placeholder is never stored.
      expect(changes.at(-1)).toBe('<p>Hi</p>');
      await flush();
      uploads[0].progress(0.5);
      expect(editor.surface.querySelector<HTMLProgressElement>('.rt-pending progress')!.value).toBe(0.5);
      uploads[0].resolve('41');
      await flush();
      expect(changes.at(-1)).toBe('<p>Hi</p><figure class="rt-md"><img data-attachment="41" alt=""></figure>');
      const img = editor.surface.querySelector('img')!;
      expect(img.getAttribute('src')).toBe('/api/note/01abc/attachments/41');
    });
    it('a failed upload removes its placeholder and says why', async () => {
      const { images, uploads } = source();
      const { editor, changes } = setup('<p>Hi</p>', images);
      paste(editor, { files: [png()] });
      await flush();
      uploads[0].reject(new ImageError('Use an image up to 2 MiB'));
      await flush();
      expect(editor.surface.querySelector('.rt-pending')).toBeNull();
      expect(editor.element.querySelector('.rt-err')!.textContent).toBe('Use an image up to 2 MiB');
      expect(changes.at(-1) ?? '<p>Hi</p>').toBe('<p>Hi</p>');
    });
    it('refuses an SVG file with a message', () => {
      const { editor } = setup('<p>Hi</p>', source().images);
      paste(editor, { files: [new File(['<svg onload="x()"/>'], 'logo.svg', { type: 'image/svg+xml' })] });
      expect(editor.surface.querySelector('figure')).toBeNull();
      expect(editor.element.querySelector('.rt-err')!.textContent).toMatch(/SVG images are not allowed/);
    });
    it('undo after an upload brings back the image, not a placeholder', async () => {
      const { images, uploads } = source();
      const { editor, changes } = setup('<p>Hi</p>', images);
      paste(editor, { files: [png()] });
      await flush();
      uploads[0].resolve('42');
      await flush();
      editor.surface.dispatchEvent(new InputEvent('beforeinput', { inputType: 'historyUndo', bubbles: true, cancelable: true }));
      expect(changes.at(-1)).toBe('<p>Hi</p>');
      editor.surface.dispatchEvent(new InputEvent('beforeinput', { inputType: 'historyRedo', bubbles: true, cancelable: true }));
      expect(changes.at(-1)).toBe('<p>Hi</p><figure class="rt-md"><img data-attachment="42" alt=""></figure>');
    });
    it('sizes, describes and removes an image with its tools', async () => {
      const { editor, changes } = setup('<figure class="rt-md"><img data-attachment="7" alt=""></figure><p>x</p>', source().images);
      const tool = (action: string) => editor.surface.querySelector(`[data-image-action="${action}"]`)!
        .dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }));
      tool('rt-full');
      expect(changes.at(-1)).toBe('<figure class="rt-full"><img data-attachment="7" alt=""></figure><p>x</p>');
      tool('alt');
      const [alt, caption] = Array.from(document.querySelectorAll<HTMLInputElement>('.rt-link input'));
      alt.value = 'Site plan'; caption.value = '  Ground   floor ';
      document.querySelector('.rt-link')!.dispatchEvent(new Event('submit', { cancelable: true }));
      expect(changes.at(-1)).toBe('<figure class="rt-full"><img data-attachment="7" alt="Site plan"><figcaption>Ground floor</figcaption></figure><p>x</p>');
      tool('remove');
      expect(changes.at(-1)).toBe('<p>x</p>');
    });
    it('copy marks images with their record; a paste into the same record keeps the reference', () => {
      const { editor, changes } = setup('<p>a</p><figure class="rt-md"><img data-attachment="7" alt="x"></figure><p>b</p>', source().images);
      const blocks = Array.from(editor.surface.children);
      window.getSelection()!.setBaseAndExtent(blocks[0].firstChild!, 0, blocks[2].firstChild!, 1);
      document.dispatchEvent(new Event('selectionchange'));
      const data: Record<string, string> = {};
      const event = new Event('copy', { bubbles: true, cancelable: true });
      Object.defineProperty(event, 'clipboardData', { value: { setData: (kind: string, value: string) => { data[kind] = value; } } });
      editor.surface.dispatchEvent(event);
      expect(data['text/html']).toContain('<figure data-record="note/01abc/attachments" class="rt-md"><img data-attachment="7" alt="x"></figure>');
      window.getSelection()!.collapse(editor.surface.children[2].firstChild!, 1);
      document.dispatchEvent(new Event('selectionchange'));
      paste(editor, { html: data['text/html'] });
      expect(changes.at(-1)!.match(/data-attachment="7"/g)).toHaveLength(2);
    });
    it('a paste from another record uploads the image again; one of unknown origin is left out', async () => {
      const { images, uploads } = source();
      const { editor, changes } = setup('<p>x</p>', images);
      paste(editor, { html: '<figure data-record="note/01zzz/attachments" class="rt-sm"><img data-attachment="9" alt="Plan"></figure><p>y</p><figure class="rt-md"><img data-attachment="10"></figure>' });
      expect(images.copy).toHaveBeenCalledWith('note/01zzz/attachments', '9');
      await flush();
      expect(uploads).toHaveLength(1);
      uploads[0].resolve('77');
      await flush();
      expect(changes.at(-1)).toBe('<p>x</p><figure class="rt-sm"><img data-attachment="77" alt="Plan"></figure><p>y</p>');
      expect(changes.at(-1)).not.toContain('data-attachment="9"');
      expect(changes.at(-1)).not.toContain('data-attachment="10"');
    });
  });

  describe('the read-only view', () => {
    it('loads images through the record route and marks a missing one', () => {
      const view = document.createElement('div');
      view.append(renderView(parseHTML('<figure class="rt-sm"><img data-attachment="5" alt="Plan"><figcaption>Floor</figcaption></figure>'), { imageUrl: id => `/api/note/1/attachments/${id}` }));
      document.body.append(view);
      const img = view.querySelector('img')!;
      expect(img.getAttribute('src')).toBe('/api/note/1/attachments/5');
      expect(view.querySelector('figure')!.className).toBe('rt-sm');
      img.dispatchEvent(new Event('error'));
      expect(view.querySelector('figure')!.classList.contains('rt-missing')).toBe(true);
      expect(img.alt).toBe('Plan (image no longer available)');
    });
    it('without an image source shows the alt text, never a URL', () => {
      const view = document.createElement('div');
      view.append(renderView(parseHTML('<figure class="rt-md"><img data-attachment="5" alt="Plan"></figure>')));
      expect(view.querySelector('img')).toBeNull();
      expect(view.textContent).toBe('Plan');
    });
  });
});

describe("rich text fields", () => {
  // The RichText field type in forms: BaseField, InlineValue (read first, edit in place), the read-only
  // view, list cells, filters, and phone width.
  afterEach(cleanup);

  const meta = { name: 'brief', type: 'richtext', label: 'Brief', max_length: 20000 };
  const beforeinput = (target: Element, inputType: string, data: string | null = null) =>
    target.dispatchEvent(new InputEvent('beforeinput', { inputType, data, bubbles: true, cancelable: true }));

  describe('RichText field', () => {
    it('BaseField edits with the editor, labelled by the field label, and writes the field', () => {
      const field = localField(meta, '<p>Hi</p>');
      const host = render(() => BaseField({ field }));
      const surface = host.querySelector<HTMLElement>('.rt-surface')!;
      expect(surface.getAttribute('aria-labelledby')).toBe(host.querySelector('label')!.id);
      expect(host.querySelector('.fld')!.classList.contains('full')).toBe(true);
      surface.focus();
      const text = surface.querySelector('p')!.firstChild!;
      window.getSelection()!.collapse(text, 2);
      beforeinput(surface, 'insertText', '!');
      expect(field.value.get()).toBe('<p>Hi!</p>');
    });
    it('writes null for an empty document and says when it is required', () => {
      const field = localField({ ...meta, required: true }, '<p>x</p>');
      const control = FieldControl(field, { commitOn: 'manual' });
      render(() => control.element);
      const surface = control.element.querySelector<HTMLElement>('.rt-surface')!;
      control.focus();
      window.getSelection()!.collapse(surface.querySelector('p')!.firstChild!, 1);
      beforeinput(surface, 'deleteContentBackward');
      expect(field.value.get()).toBe('<p>x</p>'); // manual: nothing written until commit
      expect(control.commit()).toBe(false);
      expect(field.error.get()).toBe('Brief is required');
    });
    it('is read only when locked', () => {
      const field = localField(meta, '<p>x</p>', { locked: true });
      const host = render(() => BaseField({ field }));
      expect(host.querySelector('.rt-surface')!.getAttribute('contenteditable')).toBe('false');
    });
    it('shows formatted text at rest, with nested lists and safe links', () => {
      const view = RichTextView('<h2>Scope</h2><ul><li>a<ul><li>b</li></ul></li></ul><ul data-type="checklist"><li data-checked="true">done</li></ul>'
        + '<p><a href="https://evlet.io">site</a> <a href="javascript:alert(1)">bad</a></p>');
      document.body.append(view);
      expect(view.querySelector('h2')!.textContent).toBe('Scope');
      expect(view.querySelectorAll('ul ul li')).toHaveLength(1);
      expect(view.querySelector('li[data-checked="true"] .rt-check')!.getAttribute('aria-label')).toBe('Done');
      const links = view.querySelectorAll('a');
      expect(links).toHaveLength(1);
      expect(links[0].getAttribute('rel')).toBe('noopener noreferrer nofollow');
      expect(view.innerHTML).not.toMatch(/javascript/);
    });
    it('displayValue updates when the value changes', () => {
      const field = localField(meta, '<p>one</p>');
      const host = render(() => displayValue(field));
      expect(host.textContent).toBe('one');
      field.value.set('<p>two</p>');
      expect(host.textContent).toBe('two');
      field.value.set(null);
      expect(host.textContent).toBe('Not set');
    });
    it('InlineValue: Enter adds a line, Ctrl or Cmd Enter saves, links at rest are text', async () => {
      const field = localField(meta, '<p>see <a href="https://evlet.io">docs</a></p>');
      const save = vi.fn(async () => true);
      const host = render(() => InlineValue({ field, save, confirm: false }));
      expect(host.querySelector('button.fval a')).toBeNull();
      expect(host.querySelector('button.fval .rt-a')!.textContent).toBe('docs');
      host.querySelector<HTMLButtonElement>('button.fval')!.click();
      const surface = host.querySelector<HTMLElement>('.rt-surface')!;
      surface.focus();
      window.getSelection()!.collapse(surface.querySelector('p')!.firstChild!, 3);
      beforeinput(surface, 'insertParagraph');
      const enter = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
      surface.dispatchEvent(enter);
      expect(save).not.toHaveBeenCalled();
      surface.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', ctrlKey: true, metaKey: true, bubbles: true, cancelable: true }));
      await Promise.resolve();
      expect(field.value.get()).toBe('<p>see</p><p>&nbsp;<a href="https://evlet.io">docs</a></p>');
      expect(save).toHaveBeenCalledTimes(1);
    });
    it('lists show plain text', () => {
      expect(formatValue(meta as any, '<h2>Scope</h2><ul><li>Survey &amp; plan</li></ul>')).toBe('Scope\nSurvey & plan');
      expect(formatValue(meta as any, null)).toBe('');
    });
    it('filters offer only text matching', () => {
      const conditions = conditionsFor({ ...meta, required: false, read_only: false, operators: ['contains', 'icontains', 'nicontains', 'isnull'] } as any);
      expect(conditions.length).toBeGreaterThan(0);
      expect(conditions.every(item => item.needs.every(op => ['contains', 'icontains', 'nicontains', 'isnull'].includes(op)))).toBe(true);
    });
  });
});
