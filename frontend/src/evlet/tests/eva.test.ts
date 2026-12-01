// Eva, the assistant: the chat, tool calls and their follow-ups, and the AI pages in Controls and Settings.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { adminRoutes, byText, click, requests, screen, start, stopAll, text, typeInto, until, type Route, lastToast } from './screens-helpers';
import { copy, server, type Sent } from './server';
import { Markdown, EvaThread } from '../eva/chat';
import { mount } from '../dom';
import { cell } from '../reactive';
import { follow } from '../eva/client';
import { Controls, controlsRouter } from '../controls/app';
import { ControlsClient } from '../controls/client';
import { MyAIClient, MyAIPage } from '../settings/ai';
import { ConsentClient, ConsentPage } from '../settings/consent';

// Eva's screens against a stub of /api/_eva: hidden without Eva, a chat that streams activity rows and an
// answer, approvals, the allowance-used state, scheduled tasks and the Controls usage page.
describe('eva', () => {
  const reply = (body: unknown, status = 200) => ({ status, body, etag: null });
  const status = (exhausted = false) => ({ models: ['Standard'], model: 'Standard', choose_model: false, tasks: true, pending_approvals: 0,
    allowance: { limit: '25.00', unit: 'aed', period: 'week', used: exhausted ? '25.00' : '6.80', resets: 1794268800, resets_text: '09-11-2026 00:00', exhausted },
    files: { max_size: 1048576, max_files: 5, kinds: ['.csv', '.pdf'] } });
  const conversation = { id: 7, title: 'Overdue invoices', created_at: 1793600000, updated_at: 1793600000, archived: false, task_id: null, context: null };
  const stored = (runs: unknown[], messages: unknown[]) => ({ conversation, messages, runs, files: [], usage: { tokens: 2770, cost: '0.06' } });
  const done = { id: 3, status: 'completed', error: null, model: 'Standard', origin: 'eva', started_at: 1793600000, finished_at: 1793600010,
    activities: [{ call_id: 'c1', tool: 'list_records', label: 'Read invoice', status: 'done', summary: '23 records', duration_ms: 180,
      inputs: { model: 'invoice', filters: ['status'] }, records: [{ model: 'invoice', id: 118 }] }] };
  const messages = [{ id: 1, run_id: 3, role: 'user', content: 'Which invoices are overdue?', created_at: 1793600000, files: [] },
    { id: 2, run_id: 3, role: 'assistant', content: 'There are **23 invoices** overdue.\n\n| Customer | Outstanding (AED) |\n|---|---|\n| Gulf Freight LLC | 148,200.00 |', created_at: 1793600010, files: [] }];

  afterEach(() => stopAll());

  const evaRoutes = (extra: Route[] = [], exhausted = false): Route[] => [
    ['GET', /\/api\/_eva$/, reply(status(exhausted))],
    ['GET', /\/api\/_eva\/conversations(\?.*)?$/, reply({ items: [conversation], archived: 2, next: null })],
    ...extra, ...adminRoutes(),
  ];

  describe('Eva', () => {
    it('is not in the sidebar when the server has no Eva for this person', async () => {
      const { host } = start(adminRoutes(), '/docs');
      await until(() => expect(host.querySelector('.sidebar')).not.toBeNull());
      expect(byText(host, '.nav-item', 'Eva')).toBeNull();
    });

    it('never asks /api/_eva when /api/_settings/me says Eva does not answer, so nothing fails or logs', async () => {
      const errors = vi.spyOn(console, 'error');
      const settings = copy(screen.settings_me);
      (settings.body as any).eva = false;
      const eva = vi.fn(() => reply({ error: 'Route not found' }, 404));
      const { host, sent } = start([...adminRoutes(), ['GET', /\/api\/_settings\/me$/, settings], ['GET', /\/api\/_eva(\/.*)?$/, eva]], '/settings/ai');
      await until(() => expect(host.querySelector('.sidebar')).not.toBeNull());
      await until(() => expect(requests(sent, 'GET', /\/api\/_settings\/me\/ai$/).length).toBeGreaterThan(0));
      expect(requests(sent, 'GET', /\/api\/_eva/)).toHaveLength(0);
      expect(eva).not.toHaveBeenCalled();
      expect(byText(host, '.nav-item', 'Eva')).toBeNull();
      expect(errors).not.toHaveBeenCalled();
      errors.mockRestore();
    });

    it('asks /api/_eva when /api/_settings/me says Eva answers', async () => {
      const settings = copy(screen.settings_me);
      (settings.body as any).eva = true;
      const { host, sent } = start([...evaRoutes(), ['GET', /\/api\/_settings\/me$/, settings]], '/docs');
      await until(() => expect(byText(host, '.nav-item', 'Eva')).not.toBeNull());
      expect(requests(sent, 'GET', /\/api\/_eva$/)).toHaveLength(1);
    });

    it('rebuilds a stored chat: activity rows open for details, the answer renders as a table', async () => {
      const { host } = start(evaRoutes([['GET', /\/api\/_eva\/conversations\/7$/, reply(stored([done], messages))]]), '/eva/7');
      await until(() => expect(text(host)).toContain('There are 23 invoices overdue.'));
      expect(byText(host, '.nav-item', 'Eva')).not.toBeNull();
      const row = host.querySelector('.eva-act') as HTMLDetailsElement;
      expect(text(row.querySelector('summary'))).toBe('Read invoice · 23 records');
      expect(text(row.querySelector('.eva-detail'))).toContain('list_records');
      expect(row.querySelector('.eva-detail a')!.getAttribute('href')).toBe('/app/invoice/118');
      expect(text(host.querySelector('.eva-table'))).toContain('Gulf Freight LLC148,200.00');
      expect(host.querySelector('.eva-table td.r')).not.toBeNull();
      expect(text(host.querySelector('.eva-thread-head'))).toContain('2,770 tokens · AED 0.06');
      expect(text(host.querySelector('.eva-side'))).toContain('Overdue invoices');
    });

    it('sends a message, follows the run and shows it finished', async () => {
      let polls = 0;
      const events = [
        { id: 1, type: 'run.started', at: 1, run_id: 4 }, { id: 2, type: 'tool.started', at: 1, call_id: 'c9', tool: 'list_records', label: 'Reading project…' },
        { id: 3, type: 'tool.completed', at: 1, call_id: 'c9', tool: 'list_records', label: 'Read project', summary: '1 record', duration_ms: 9, inputs: { model: 'project' }, records: [] },
        { id: 4, type: 'message.delta', at: 1, text: 'One project.' }, { id: 5, type: 'run.completed', at: 1, run_id: 4, status: 'completed' }];
      const finished = { ...done, id: 4, activities: [{ call_id: 'c9', tool: 'list_records', label: 'Read project', status: 'done', summary: '1 record', duration_ms: 9, inputs: { model: 'project' }, records: [] }] };
      const { host, sent } = start(evaRoutes([
        ['POST', /\/api\/_eva\/conversations$/, reply(conversation, 201)],
        ['POST', /\/api\/_eva\/conversations\/7\/messages$/, reply({ run: { id: 4, status: 'running' }, message: { id: 9, run_id: 4, role: 'user', content: 'How many projects?', created_at: 1, files: [] } }, 202)],
        ['GET', /\/api\/_eva\/runs\/4\/events/, () => reply({ items: polls++ ? [] : events, status: 'completed', done: polls > 1 })],
        ['GET', /\/api\/_eva\/conversations\/7$/, () => reply(stored(polls > 1 ? [finished] : [{ ...finished, status: 'running', activities: [] }],
          [{ id: 9, run_id: 4, role: 'user', content: 'How many projects?', created_at: 1, files: [] }, ...(polls > 1 ? [{ id: 10, run_id: 4, role: 'assistant', content: 'One project.', created_at: 2, files: [] }] : [])]))],
      ]), '/eva');
      await until(() => expect(text(host)).toContain('What can I help with?'));
      typeInto(host.querySelector('.eva-compose textarea')!, 'How many projects?');
      click(host.querySelector('.eva-send'));
      await until(() => expect(requests(sent, 'POST', /\/messages$/)).toHaveLength(1));
      expect(requests(sent, 'POST', /\/messages$/)[0].body).toEqual({ text: 'How many projects?', files: [] });
      await until(() => expect(text(host.querySelector('.eva-msgs'))).toContain('One project.'), 4000);
      await until(() => expect(text(host.querySelector('.eva-act summary'))).toBe('Read project · 1 record'), 4000);
    });

    it('shows an approval card and answers it as the person', async () => {
      const approval = { id: 12, tool: 'run_action', origin: 'eva', client: 'Eva', run_id: 5, arguments: {}, status: 'pending', created_at: 1793600000, expires_at: 1793686400,
        summary: { model: 'invoice', id: 142, action: 'confirm', group: 'confirm', record: { name: 'INV-2026-0142', total: '18375.00' } } };
      const waiting = { ...done, id: 5, status: 'awaiting_approval', activities: [{ call_id: 'a1', tool: 'run_action', label: 'Running confirm on invoice 142', status: 'approval', approval }] };
      const { host, sent } = start(evaRoutes([
        ['GET', /\/api\/_eva\/conversations\/7$/, reply(stored([waiting], [{ id: 1, run_id: 5, role: 'user', content: 'Confirm it', created_at: 1, files: [] }]))],
        ['POST', /\/api\/_tools\/approvals\/12$/, reply({ ...approval, status: 'approved' })],
        ['GET', /\/api\/_eva\/runs\/5\/events/, reply({ items: [], status: 'completed', done: true })],
      ]), '/eva/7');
      await until(() => expect(host.querySelector('.eva-approve')).not.toBeNull());
      const card = host.querySelector('.eva-approve')!;
      expect(text(card)).toContain('Eva wants to confirm a document');
      expect(text(card)).toContain('INV-2026-0142');
      expect((host.querySelector('.eva-compose textarea') as HTMLTextAreaElement).disabled).toBe(true);
      click(byText(card, 'button', 'Approve'));
      await until(() => expect(requests(sent, 'POST', /approvals\/12$/)).toHaveLength(1));
      expect(requests(sent, 'POST', /approvals\/12$/)[0].body).toEqual({ approve: true });
    });

    it('replaces the message box with the allowance notice when it is used up', async () => {
      const { host } = start(evaRoutes([], true), '/eva');
      await until(() => expect(text(host)).toContain('You have used your Eva allowance for now'));
      expect(text(host.querySelector('.eva-quota'))).toContain('AED 25.00 of AED 25.00 used. It resets on 09-11-2026 00:00 GST.');
      expect(host.querySelector('.eva-compose textarea')).toBeNull();
    });

    it('reads a schedule from plain words and creates the task', async () => {
      const task = { id: 1, name: 'Review my overdue invoices', instructions: 'Review my overdue invoices.', cron: '0 9 * * 1', timezone: 'Asia/Dubai', active: true,
        allow_changes: false, created_at: 1, last_run_at: null, last_status: null, next_run_at: 1794200400 };
      let created = false;
      const { host, sent } = start(evaRoutes([
        ['GET', /\/api\/_eva\/tasks$/, () => reply({ items: created ? [task] : [], limit: 10, jobs: true })],
        ['POST', /\/api\/_eva\/tasks\/parse$/, reply({ cron: '0 9 * * 1', summary: 'Mondays at 09:00', instructions: 'Review my overdue invoices.', name: 'Review my overdue invoices',
          timezone: 'Asia/Dubai', next: ['09-11-2026 09:00', '16-11-2026 09:00', '23-11-2026 09:00'] })],
        ['POST', /\/api\/_eva\/tasks$/, () => { created = true; return reply(task, 201); }],
      ]), '/eva/tasks');
      await until(() => expect(text(host)).toContain('No scheduled tasks yet'));
      click(byText(host, '.ph-actions button', 'New task'));
      await until(() => expect(document.querySelector('#eva-task-text')).not.toBeNull());
      typeInto(document.querySelector('#eva-task-text')!, 'Every Monday at 9 AM, review my overdue invoices.');
      await until(() => expect(text(document.querySelector('.eva-parsed'))).toContain('Mondays at 09:00'), 3000);
      expect((document.querySelector('#eva-task-cron') as HTMLInputElement).value).toBe('0 9 * * 1');
      click(byText(document.body, '.modal button', 'Create task'));
      await until(() => expect(requests(sent, 'POST', /\/api\/_eva\/tasks$/)).toHaveLength(1));
      expect(requests(sent, 'POST', /\/api\/_eva\/tasks$/)[0].body).toMatchObject({ cron: '0 9 * * 1', allow_changes: false, name: 'Review my overdue invoices' });
      await until(() => expect(text(host)).toContain('Review my overdue invoices'));
    });

    it("shows an administrator's pause and offers no way around it", async () => {
      const task = { id: 2, name: 'Weekly', instructions: 'Summarise.', cron: '0 9 * * 1', timezone: 'Asia/Dubai', active: false, paused_by_admin: true,
        allow_changes: false, created_at: 1, last_run_at: null, last_status: null, next_run_at: null };
      const { host } = start(evaRoutes([['GET', /\/api\/_eva\/tasks$/, reply({ items: [task], limit: 10, jobs: true })]]), '/eva/tasks');
      await until(() => expect(text(host)).toContain('Paused by an administrator'));
      expect((host.querySelector('[aria-label="Weekly on"]') as HTMLButtonElement).disabled).toBe(true);
    });
  });

  describe('Eva Markdown', () => {
    it('builds elements and never parses HTML', () => {
      const node = Markdown('**Hi** <img src=x onerror=alert(1)>\n\n- one\n- `two`\n\n```\n<b>code</b>\n```') as HTMLElement;
      expect(node.querySelector('img')).toBeNull();
      expect(node.querySelector('strong')!.textContent).toBe('Hi');
      expect(node.querySelectorAll('li')).toHaveLength(2);
      expect(node.querySelector('pre code')!.textContent).toBe('<b>code</b>');
    });
  });
});

describe('tool follow-ups', () => {
  const reply=(body:any,status=200)=>({body,status,etag:null});
  const status:any={models:['Standard'],model:'Standard',choose_model:false,tasks:true,pending_approvals:0,allowance:{limit:'25.00',unit:'aed',period:'week',used:'0',resets:1,exhausted:false},files:{max_size:1048576,max_files:5,kinds:['.csv']}};
  const conversation={id:7,title:'Audit chat',created_at:1,updated_at:1,archived:false,task_id:null,context:null};
  const stored={conversation,messages:[],runs:[],files:[],usage:{tokens:0,cost:'0'}};
  afterEach(()=>{stopAll();vi.restoreAllMocks()});

  it('suppresses a polling response after the watcher is stopped', async () => {
    let finish!: (value: unknown) => void;
    const onEvent = vi.fn(), onEnd = vi.fn();
    const eva: any = { events: () => new Promise(resolve => { finish = resolve; }) };
    const stop = follow(eva, 4, onEvent, onEnd);
    stop();
    finish({ items: [{ id: 1, type: 'run.completed' }], status: 'completed', done: true });
    await Promise.resolve();
    expect(onEvent).not.toHaveBeenCalled();
    expect(onEnd).not.toHaveBeenCalled();
  });

  it('keeps files attached after an earlier message was submitted', async () => {
    let finish!: (value: unknown) => void;
    let nextFile = 0;
    const eva: any = {
      open: async () => stored, status: async () => status,
      send: () => new Promise(resolve => { finish = resolve; }),
      upload: async (name: string) => ({ id: ++nextFile, name, size: 4, kind: 'upload' }),
      events: () => new Promise(() => {}),
    };
    const ctx: any = { crumbs: cell([]), router: { href: () => '/eva' }, api: {} };
    const host = document.createElement('div'); document.body.append(host);
    const unmount = mount(host, () => EvaThread({ ctx, eva, status: cell(status), id: 7 }));
    try {
      await until(() => expect(host.querySelector('.eva-none')).toBeNull());
      const input = host.querySelector('input[type=file]') as HTMLInputElement;
      const attach = (name: string) => {
        Object.defineProperty(input, 'files', { configurable: true, value: [new File(['data'], name, { type: 'text/csv' })] });
        input.dispatchEvent(new Event('change', { bubbles: true }));
      };
      attach('sent.csv');
      await until(() => expect(host.querySelectorAll('.eva-chip')).toHaveLength(1));
      typeInto(host.querySelector('textarea') as HTMLTextAreaElement, 'First message');
      click(host.querySelector('[aria-label="Send"]'));
      await until(() => expect(finish).toBeTypeOf('function'));
      attach('new-draft.csv');
      await until(() => expect(host.querySelectorAll('.eva-chip')).toHaveLength(2));
      finish({ run: { id: 4, status: 'running' }, message: { id: 9, run_id: 4, role: 'user', content: 'First message', created_at: 1, files: [] } });
      await until(() => expect(host.querySelectorAll('.eva-chip')).toHaveLength(1));
      expect(text(host.querySelector('.eva-chip'))).toContain('new-draft.csv');
    } finally { unmount(); host.remove(); }
  });
  it('preserves newer text written while an Eva send is pending',async()=>{
   let finish:any;
   const {host}=start([
    ['GET',/\/api\/_eva$/,reply(status)],
    ['GET',/\/api\/_eva\/conversations(\?.*)?$/,reply({items:[conversation],archived:0,next:null})],
    ['GET',/\/api\/_eva\/conversations\/7$/,reply(stored)],
    ['POST',/\/api\/_eva\/conversations\/7\/messages$/,()=>new Promise(resolve=>finish=resolve)],
    ['GET',/\/api\/_eva\/runs\/4\/events/,reply({items:[],status:'running',done:false})],
    ...adminRoutes()
   ],'/eva/7');
   await until(()=>expect(host.querySelector('.eva-compose textarea')).not.toBeNull());
   const area=host.querySelector('.eva-compose textarea') as HTMLTextAreaElement;
   typeInto(area,'First sent message');click(host.querySelector('.eva-send'));
   await until(()=>expect(finish).toBeTypeOf('function'));
   expect(area.disabled).toBe(false);
   typeInto(area,'A second draft composed during the request');
   finish(reply({run:{id:4,status:'running'},message:{id:9,run_id:4,role:'user',content:'First sent message',created_at:1,files:[]}},202));
   await until(()=>expect(host.querySelector('[aria-label="Stop"]')).not.toBeNull());
   expect(area.value).toBe('A second draft composed during the request');
  });
  it('loads the advertised next page of Eva conversations',async()=>{
   const conversations=Array.from({length:50},(_,n)=>({...conversation,id:n+1,title:`Chat ${n+1}`}));
   const {host,sent}=start([
   ['GET',/\/api\/_eva$/,reply(status)],
   ['GET',/\/api\/_eva\/conversations(\?.*)?$/,({url}:any)=>url.includes('before=')?reply({items:[{...conversation,id:51,title:'Chat 51'}],archived:0,next:null}):reply({items:conversations,archived:0,next:'1:1'})],...adminRoutes()
   ],'/eva');
   await until(()=>expect(host.querySelectorAll('.eva-conv')).toHaveLength(50));
   click([...host.querySelectorAll('button')].find(x=>x.textContent?.trim()==='Load more chats')!);
   await until(()=>expect(host.querySelectorAll('.eva-conv')).toHaveLength(51));
   expect(sent.filter(x=>x.url.includes('before='))).toHaveLength(1);
  });
  it('does not start polling after an Eva thread has been unmounted',async()=>{
   let finish:any;const events=vi.fn(async()=>({items:[],done:true,status:'completed'}));
   let opens=0;
   const eva:any={open:()=>++opens===1?new Promise(resolve=>finish=resolve):Promise.resolve(stored),events,status:async()=>status};
   const ctx:any={crumbs:cell([]),router:{href:()=>'/eva'},api:{}};
   const host=document.createElement('div');document.body.append(host);
   const unmount=mount(host,()=>EvaThread({ctx,eva,status:cell(status),id:7}));
   unmount();host.remove();
   finish({...stored,runs:[{id:4,status:'running',activities:[]}]});
   await Promise.resolve(); await Promise.resolve(); expect(events).not.toHaveBeenCalled();
  });
  it('preserves edits typed in a record note while the previous save is pending',async()=>{
   const { NoteComposer }=await import('../app/composer');
   let finish:any; const sent:string[]=[];
   const host=document.createElement('div');document.body.append(host);
   const unmount=mount(host,()=>NoteComposer({api:{addRichNote:(_m:any,_i:any,note:string)=>{sent.push(note);return new Promise(resolve=>finish=resolve)}} as any,model:'customer',id:'1',onAdded:()=>{},onError:()=>{}}));
   const area=host.querySelector('[contenteditable]') as HTMLElement;
   area.focus();
   const type=(value:string)=>area.dispatchEvent(new InputEvent('beforeinput',{inputType:'insertText',data:value,bubbles:true,cancelable:true}));
   type('Original note');click(host.querySelector('.cf button'));
   await until(()=>expect(finish).toBeTypeOf('function'));
   expect(area.getAttribute('contenteditable')).toBe('true');
   type(' + newer words');expect(area.textContent).toContain('newer words');
   finish({});
   await Promise.resolve(); await Promise.resolve(); expect(area.textContent).toContain('newer words');
   expect(sent).toEqual(['<p>Original note</p>']);
   unmount();host.remove();
  });
  it('does not start a notification stream after its bell has been unmounted',async()=>{
   const { InboxButton }=await import('../app/inbox');
   let finish:any;const streams:any[]=[];
   class FakeEventSource {static CLOSED=2;closed=false;constructor(public url:string){streams.push(this)}addEventListener(){}close(){this.closed=true}}
   vi.stubGlobal('EventSource',FakeEventSource);
   try {
   const ctx:any={api:{inboxCount:async()=>0,request:()=>new Promise(resolve=>finish=resolve),url:(url:string)=>url}};
   const host=document.createElement('div');document.body.append(host);
   const unmount=mount(host,()=>InboxButton(ctx));unmount();host.remove();
   finish({data:{cursor:'audit'}});
   await Promise.resolve(); await Promise.resolve(); expect(streams).toHaveLength(0);
   }finally{vi.unstubAllGlobals()}
  });
  it('preserves completed chat nodes and expanded details while another turn streams',async()=>{
   const sources:any[]=[];
   class FakeEventSource {handlers=new Map<string,Function>();constructor(){sources.push(this)}addEventListener(type:string,fn:Function){this.handlers.set(type,fn)}close(){}}
   vi.stubGlobal('EventSource',FakeEventSource);
   try {
   const completed={id:3,status:'completed',error:null,model:'Standard',origin:'eva',started_at:1,finished_at:2,activities:[{call_id:'old',tool:'list_records',label:'Read invoices',status:'done',summary:'2 records',inputs:{model:'invoice'},records:[]}]};
   const running={id:4,status:'running',error:null,model:'Standard',origin:'eva',started_at:3,finished_at:null,activities:[]};
   const data={...stored,runs:[completed,running],messages:[{id:1,run_id:3,role:'user',content:'Earlier request',created_at:1,files:[]},{id:2,run_id:3,role:'assistant',content:'Earlier answer',created_at:2,files:[]}]};
   const eva:any={open:async()=>data,api:{url:(x:string)=>x},status:async()=>status};
   const ctx:any={crumbs:cell([]),router:{href:()=>'/eva'},api:{}};
   const host=document.createElement('div');document.body.append(host);
   const unmount=mount(host,()=>EvaThread({ctx,eva,status:cell(status),id:7}));
   await until(()=>expect(host.querySelector('details.eva-act')).not.toBeNull());
   const before=host.querySelector('details.eva-act') as HTMLDetailsElement;before.open=true;
   sources[0].handlers.get('message.delta')({data:JSON.stringify({id:1,type:'message.delta',text:'A'})});
   const after=host.querySelector('details.eva-act') as HTMLDetailsElement;
   expect(after).toBe(before);expect(after.open).toBe(true);
   unmount();host.remove();
   }finally{vi.unstubAllGlobals()}
  });
  it('renders a newly sent message and streaming answer immediately',async()=>{
   const sources:any[]=[];
   class FakeEventSource {handlers=new Map<string,Function>();constructor(){sources.push(this)}addEventListener(type:string,fn:Function){this.handlers.set(type,fn)}close(){}}
   vi.stubGlobal('EventSource',FakeEventSource);
   try {
   const message={id:9,run_id:4,role:'user',content:'New request in existing chat',created_at:1,files:[]};
   const eva:any={open:async()=>stored,send:async()=>({run:{id:4,status:'running'},message}),api:{url:(x:string)=>x},status:async()=>status};
   const ctx:any={crumbs:cell([]),router:{href:()=>'/eva'},api:{}};
   const host=document.createElement('div');document.body.append(host);
   const unmount=mount(host,()=>EvaThread({ctx,eva,status:cell(status),id:7}));
   await until(()=>expect(host.querySelector('.eva-none')).toBeNull());
   typeInto(host.querySelector('textarea') as HTMLTextAreaElement,message.content);click(host.querySelector('[aria-label="Send"]'));
   await until(()=>expect(sources).toHaveLength(1));
   sources[0].handlers.get('message.delta')({data:JSON.stringify({id:1,type:'message.delta',text:'Streamed answer'})});
   expect(text(host.querySelector('.eva-msgs'))).toContain(message.content);
   expect(text(host.querySelector('.eva-msgs'))).toContain('Streamed answer');
   expect(host.querySelector('[aria-label="Stop"]')).not.toBeNull();
   unmount();host.remove();
   }finally{vi.unstubAllGlobals()}
  });
});

// Controls MCP & AI, the personal AI assistants page and the consent page, against a stub of their routes.
describe('assistants', () => {
  const roles = ['admin', 'editor', 'viewer'].map(id => ({ id, kind: 'framework', base: null, realm: 'desk', opens_controls: id === 'admin', description: '', users: 1, app: null, declared: true }));
  const state = () => ({
    instance: { name: 'Acme', host: 'erp.acme.com', evlet: '', version: 1 }, me: { id: 1, username: 'owner', role: 'admin' }, apps: [], roles,
    models: [{ name: 'Customer', label: 'Customer', app: 'crm', scopes: [null], fields: [] }, { name: 'Invoice', label: 'Invoice', app: 'billing', scopes: [null], fields: [] }],
    scopes: { '': 'All records' }, settings: {}, controls: { allow_ips: [], require_two_step: false }, attention: [], overrides: 0,
    users: { active: 2, total: 2 }, audit: [], two_step: false, links: false, client: '127.0.0.1',
  });
  const setting = (key: string, file: unknown) => ({ kind: 'setting', key, file, value: null, changed_by: null, changed_at: null });
  const overrides = { version: 1, problems: [], items: [setting('mcp.enabled', true), setting('mcp.allow_writes', false), setting('mcp.rate', 60),
    setting('mcp.disabled_tools', []), setting('mcp.hidden_models', [])] };
  const mcp = (clients = [{ id: 7, client_name: 'Claude', username: 'rahul', role: 'editor', created_at: 1790000000, last_used: 1790000600, calls: 57 }]) =>
    ({ address: 'https://erp.acme.com/_/mcp', clients, totals: { reads: 241, writes: 0, denied: 7 } });
  const reply = (body: unknown, status = 200) => ({ status, body, etag: null });
  const running: Array<() => void> = [];
  afterEach(() => { running.splice(0).forEach(stop => stop()); stopAll(); });

  function open(routes: any[] = []) {
    window.history.replaceState(null, '', '/controls/mcp');
    const stub = server([
      ['GET', /\/api\/auth\/session$/, () => reply({ user: { id: 1, username: 'owner', role: 'admin' }, csrf: 'token' })],
      ['GET', /\/api\/_controls\/state$/, () => reply(state())],
      ['GET', /\/api\/_controls\/overrides$/, () => reply(overrides)],
      ['GET', /\/api\/_controls\/mcp$/, () => reply(mcp())],
      ...routes,
    ] as any);
    const router = controlsRouter();
    const stop = router.start();
    const host = document.createElement('div');
    document.body.append(host);
    const dispose = mount(host, () => Controls({ router, api: new ControlsClient({ fetch: stub.fetch }) }));
    running.push(() => { dispose(); stop(); });
    return { host, sent: stub.sent };
  }

  describe('Controls MCP & AI', () => {
    it('shows totals and clients, confirms before allowing writes, and signs a client out', async () => {
      const { host, sent } = open([['DELETE', /\/api\/_controls\/mcp\/7$/, () => reply(mcp([]))]]);
      await until(() => expect(text(host)).toContain('57 calls'));
      expect(text(host)).toContain('248tool calls');
      expect(text(host)).toContain('Denied by permissions7');
      expect(text(host)).toContain('https://erp.acme.com/_/mcp');
      expect(text(byText(host, 'tr', /create_record/))).toContain('Writes off');
      click(host.querySelector('[aria-label="Allow writes"]'));
      await until(() => expect(text(document.querySelector('.modal'))).toContain('Claude asks the user before each change, but other clients may not.'));
      click(byText(document.body, '.modal button', 'Allow writes'));
      await until(() => expect(text(host)).toContain('1 unsaved change'));
      expect(text(byText(host, 'tr', /create_record/))).not.toContain('Writes off');
      click(host.querySelector('[aria-label="Show Customer"]'));
      await until(() => expect(text(host)).toContain('2 unsaved changes'));
      click(byText(host, '.ctl-row-btn button', 'Sign out'));
      await until(() => expect(text(document.querySelector('.modal'))).toContain("rahul's Claude loses access straight away."));
      click(byText(document.body, '.modal button', 'Sign out'));
      await until(() => expect(text(host)).toContain('No clients connected.'));
      expect(lastToast()).toBe('Client signed out');
      expect(sent.some(item => item.method === 'DELETE' && /mcp\/7$/.test(item.url))).toBe(true);
    });
  });

  function openAt(path: string, routes: any[]) {
    window.history.replaceState(null, '', path);
    const stub = server([
      ['GET', /\/api\/auth\/session$/, () => reply({ user: { id: 1, username: 'owner', role: 'admin' }, csrf: 'token' })],
      ['GET', /\/api\/_controls\/state$/, () => reply(state())],
      ['GET', /\/api\/_controls\/overrides$/, () => reply({ ...overrides, items: [...overrides.items, setting('eva.enabled', false), setting('eva.model', ''), setting('eva.choose_model', false),
        setting('eva.disabled_tools', []), setting('eva.confirm', { create: 'never', update: 'never', confirm: 'ask', action: 'ask' }),
        setting('eva.instance_limit', { amount: null, unit: 'aed', period: 'month' }), setting('eva.user_limit', { amount: null, unit: 'aed', period: 'week' }),
        setting('eva.task_reserve', 10), setting('eva.max_steps', 12), setting('eva.max_tools', 30), setting('eva.max_seconds', 120), setting('eva.rates', {})] })],
      ...routes,
    ] as any);
    const router = controlsRouter();
    const stop = router.start();
    const host = document.createElement('div');
    document.body.append(host);
    const dispose = mount(host, () => Controls({ router, api: new ControlsClient({ fetch: stub.fetch }) }));
    running.push(() => { dispose(); stop(); });
    return { host, sent: stub.sent };
  }

  describe('Controls AI', () => {
    it('says when config.py keeps Eva off, and nothing else applies', async () => {
      const { host } = openAt('/controls/eva', [['GET', /\/api\/_controls\/eva$/, () => reply({ configured: false, active_users: 4, allowed_users: 0, jobs: true, settings: {} })]]);
      await until(() => expect(text(host)).toContain("Turned off in the application's configuration."));
      expect(host.querySelector('[aria-label="Eva"]')).toBeNull();
      expect(text(byText(host, '.ctl-rlabel', 'AI & integrations'))).toBe('AI & integrations');
      // Eva, MCP and Usage are tabs of one section.
      expect([...host.querySelectorAll('.ctl-pagetabs button')].map(text)).toEqual(['Eva', 'MCP', 'Usage']);
    });

    it('turns Eva on and asks before confirming documents, as drafts behind the change bar', async () => {
      const { host } = openAt('/controls/eva', [['GET', /\/api\/_controls\/eva$/, () => reply({ configured: true, active_users: 4, allowed_users: 2, jobs: true, settings: {},
        provider: 'OpenAI', models: ['Standard'], connector: { saved: false, status: null }, tools: [{ name: 'list_records', kind: 'read' }, { name: 'delete_record', kind: 'destructive' }] })]]);
      await until(() => expect(text(host)).toContain('Now: 2 of 4 active users.'));
      expect(text(host)).toContain('No key yet');
      click(host.querySelector('[aria-label="Eva"]'));
      await until(() => expect(text(host)).toContain('1 unsaved change'));
      const select = host.querySelector<HTMLSelectElement>('[aria-label="Eva: Change a record"]')!;
      select.value = 'ask';
      select.dispatchEvent(new Event('change'));
      await until(() => expect(text(host)).toContain('2 unsaved changes'));
    });

    it('shows usage by person without conversation titles', async () => {
      const usage = { period: 'month', from: '01-11-2026', to: '30-11-2026', note: 'Costs are estimates from your rates.', limit: { amount: '1500.00', unit: 'aed', period: 'month' },
        totals: { cost: '1128.40', input_tokens: 14900000, cached_tokens: 6200000, output_tokens: 3500000, reasoning_tokens: 0, tokens: 18400000, requests: 2316, runs: 641, tool_calls: 9842, denied: 207 },
        days: [{ day: '01-11-2026', chats: '40.10', tasks: '3.00' }, { day: '02-11-2026', chats: '22.00', tasks: '0.00' }],
        people: [{ user_id: 2, username: 'sara', requests: 914, input_tokens: 6210400, output_tokens: 1402900, cost: '462.15', allowance: { limit: '25.00', unit: 'aed', period: 'week', used: '6.80', exhausted: false } }],
        conversations: [{ id: 1207, task: false, username: 'sara', messages: 58, tokens: 1204600, cost: '71.90' }] };
      const { host } = openAt('/controls/usage', [['GET', /\/api\/_controls\/eva\/usage/, () => reply(usage)]]);
      await until(() => expect(text(host)).toContain('AED 1128.40'));
      expect(text(host)).toContain('75%');
      expect(text(byText(host, 'tr', /sara/))).toContain('462.15');
      expect(text(byText(host, 'tr', /Conversation 1207/))).toContain('71.90');
      expect(host.querySelectorAll('.eva-chart rect.bar').length).toBe(3);
    });

    it('lists tool calls from every origin and opens one for its redacted inputs', async () => {
      const call = { id: 9, at: 1793600000, username: 'sara', origin: 'mcp', client: 'Claude', run_id: null, tool: 'update_record', model: 'customer', record_id: 58,
        kind: 'write', outcome: 'ok', duration_ms: 22, error: null, inputs: { model: 'customer', id: 58, values: ['name'] } };
      const { host, sent } = openAt('/controls/log', [['GET', /\/api\/_controls\/tools/, () => reply({ items: [call], next: null })]]);
      await until(() => expect(text(host)).toContain('MCP · Claude'));
      click(byText(host, 'tr', /update_record/));
      await until(() => expect(text(host)).toContain('{"model":"customer","id":58,"values":["name"]}'));
      const origin = host.querySelector<HTMLSelectElement>('[aria-label="Through"]')!;
      origin.value = 'eva';
      origin.dispatchEvent(new Event('change'));
      await until(() => expect(sent.some(item => /tools\?origin=eva/.test(item.url))).toBe(true));
    });
  });

  const mine = (writes: boolean, clients = [{ id: 3, client_name: 'Claude', created_at: 1790000000, last_used: null, calls: 0, allow_changes: false, apps: null }]) => ({
    enabled: true, writes, address: 'https://erp.acme.com/_/mcp', clients, apps: ['crm', 'billing'], chosen: null,
    requests: [{ at: 1790000600, client_name: 'Claude', tool: 'list_records', model: 'customer', kind: 'read', outcome: 'denied' }],
  });

  describe('Personal AI assistants', () => {
    it('shows the connect steps, the writes-off state, my requests, and saves apps and disconnects', async () => {
      const stub = server([
        ['GET', /\/api\/_settings\/me\/ai$/, () => reply(mine(false))],
        ['PATCH', /\/api\/_settings\/me\/ai$/, (request: Sent) => reply({ ...mine(false), chosen: request.body.apps })],
        ['DELETE', /\/api\/_settings\/me\/ai\/3$/, () => reply(mine(false, []))],
      ] as any);
      const host = document.createElement('div');
      document.body.append(host);
      running.push(mount(host, () => MyAIPage({ api: new MyAIClient({ fetch: stub.fetch }) })));
      await until(() => expect(text(host)).toContain('Your admin has turned off changes'));
      expect(text(host)).toContain('Add custom connector');
      expect(text(host)).toContain('https://erp.acme.com/_/mcp');
      expect(host.querySelector<HTMLButtonElement>('[aria-label="Can make changes"]')!.disabled).toBe(true);
      expect(text(byText(host, 'tr', /list_records/))).toContain('Not allowed');
      click(host.querySelector('[aria-label="billing"]'));
      await until(() => expect(stub.sent.find(item => item.method === 'PATCH')?.body).toEqual({ apps: ['crm'] }));
      click(byText(host, 'button', 'Disconnect'));
      await until(() => expect(text(document.querySelector('.modal'))).toContain('It loses access straight away.'));
      click(byText(document.body, '.modal button', 'Disconnect'));
      await until(() => expect(text(host)).toContain('Follow the steps above to connect one.'));
    });

    it('lets a person allow changes when the workspace does', async () => {
      const stub = server([
        ['GET', /\/api\/_settings\/me\/ai$/, () => reply(mine(true))],
        ['PATCH', /\/api\/_settings\/me\/ai\/3$/, (request: Sent) => reply(mine(true, [{ ...mine(true).clients[0], allow_changes: request.body.allow_changes }]))],
      ] as any);
      const host = document.createElement('div');
      document.body.append(host);
      running.push(mount(host, () => MyAIPage({ api: new MyAIClient({ fetch: stub.fetch }) })));
      await until(() => expect(text(host)).toContain('Assistants can make changes if you allow it below.'));
      click(host.querySelector('[aria-label="Can make changes"]'));
      await until(() => expect(lastToast()).toBe('Changes allowed'));
      expect(stub.sent.find(item => item.method === 'PATCH')!.body).toEqual({ allow_changes: true });
    });
  });

  describe('Consent page', () => {
    const place = (search: string) => {
      const visited: string[] = [];
      return { visited, location: { pathname: '/_/oauth/authorize', search, assign: (url: string) => { visited.push(url); } } };
    };

    it('sends a signed-out person to sign in and back', async () => {
      const stub = server([['GET', /\/api\/auth\/session$/, () => reply({ user: null })]] as any);
      const { visited, location } = place('?client_id=mcp_1&state=x');
      running.push(mount(document.body.appendChild(document.createElement('div')), () => ConsentPage({ api: new ConsentClient({ fetch: stub.fetch }), location })));
      await until(() => expect(visited).toEqual(['/login?next=' + encodeURIComponent('/_/oauth/authorize?client_id=mcp_1&state=x')]));
    });

    it('shows the client, posts the answer with the choice and follows the redirect', async () => {
      const stub = server([
        ['GET', /\/api\/auth\/session$/, () => reply({ user: { id: 2, username: 'rahul', role: 'editor' }, csrf: 'token' })],
        ['GET', /\/api\/_oauth\/authorize\?client_id=mcp_1/, () => reply({ client: 'Claude', returns_to: 'claude.ai', user: 'rahul', writes: true })],
        ['POST', /\/api\/_oauth\/authorize$/, () => reply({ redirect: 'https://claude.ai/api/mcp/auth_callback?code=abc&state=x' })],
      ] as any);
      const { visited, location } = place('?client_id=mcp_1&state=x');
      const host = document.body.appendChild(document.createElement('div'));
      running.push(mount(host, () => ConsentPage({ api: new ConsentClient({ fetch: stub.fetch }), location })));
      await until(() => expect(text(host)).toContain('Connect Claude?'));
      expect(text(host)).toContain('claude.ai');
      click(byText(host, '.sw-wrap', 'Let it make changes too'));
      click(byText(host, 'button', 'Allow'));
      await until(() => expect(visited).toEqual(['https://claude.ai/api/mcp/auth_callback?code=abc&state=x']));
      const posted = stub.sent.find(item => item.method === 'POST')!;
      expect(posted.body).toEqual({ query: 'client_id=mcp_1&state=x', approve: true, allow_changes: true });
      expect(posted.headers['x-csrf-token']).toBe('token');
    });

    it('shows a request problem instead of redirecting', async () => {
      const stub = server([
        ['GET', /\/api\/auth\/session$/, () => reply({ user: { id: 2, username: 'rahul', role: 'editor' }, csrf: 'token' })],
        ['GET', /\/api\/_oauth\/authorize/, () => reply({ error: "The assistant asked to return to an address it didn't register." }, 400)],
      ] as any);
      const { visited, location } = place('?client_id=mcp_1&redirect_uri=https://evil.test');
      const host = document.body.appendChild(document.createElement('div'));
      running.push(mount(host, () => ConsentPage({ api: new ConsentClient({ fetch: stub.fetch }), location })));
      await until(() => expect(text(host)).toContain("Can't connect"));
      expect(text(host)).toContain("address it didn't register");
      expect(visited).toEqual([]);
    });
  });
});
