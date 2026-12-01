"""Helpers for the ai area: a scripted AI provider, Eva apps, MCP and OAuth calls, fake mail and OAuth servers."""

import asyncio
import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import secrets
import socket
import socketserver
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit

from evlet import AI, Application, LocalAuth, Rule, Security, qb
from support import start, PASSWORD, client, http

ORIGIN = 'http://127.0.0.1:8000'
CALLBACK = 'https://claude.ai/api/mcp/auth_callback'
NEVER = {'create': 'never', 'update': 'never', 'confirm': 'never', 'action': 'never'}


# ---------- small apps ----------



def add_user(app, role):
    assert client(app)('POST', '/api/auth/users', {'username': role, 'password': PASSWORD, 'role': role})[0] == 201
    return client(app, role)


def user_id(app, username):
    with app.database._connection() as connection:
        return connection.run(qb.select('evlet_users', 'id').where(username=username)).value()


def key(app, user, access, models=None, name=None):
    """An API key for user and a caller(method, path, data) that sends it."""
    created = client(app)('POST', '/api/_controls/keys', {'name': name or f'{access} script', 'user': user, 'scope': {'access': access, 'models': models}})
    assert created[0] == 201, created
    token = created[1]['token']

    def call(method, path, data=None):
        return http(app, method, path, data, headers={b'authorization': f'Bearer {token}'.encode(), b'x-evlet-request': b''})
    return call


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


# ---------- Eva ----------

class Script:
    """A provider that answers from a list of turns: ('text', ...), ('tool_call', {...}) and ('usage', {...}) items.
    before[n] runs just before the n-th request is answered."""

    def __init__(self, *turns):
        self.turns, self.requests, self.before = list(turns), [], {}

    def stream(self, request):
        self.requests.append(request)
        hook = self.before.pop(len(self.requests), None)
        if hook is not None:
            hook()
        yield from self.turns.pop(0) if self.turns else [('text', 'Done.')]


class Blocked:
    """A provider whose answer waits until release is set."""

    def __init__(self):
        self.entered, self.release, self.closed = threading.Event(), threading.Event(), threading.Event()

    def stream(self, request):
        self.entered.set()
        try:
            assert self.release.wait(10)
            yield 'text', 'Done'
        finally:
            self.closed.set()


def call(tool, **arguments):
    return ('tool_call', {'id': f'call_{tool}_{len(arguments)}', 'name': tool, 'arguments': json.dumps(arguments)})


def usage(input=1000, output=200, cached=0):
    return ('usage', {'input': input, 'output': output, 'cached': cached, 'reasoning': 0})


RATES = {'Standard': {'input': '7.35', 'cached': '1.84', 'output': '29.38'}}


def make_eva(folder, monkeypatch, hashed, provider=None, *, ai=True, enabled=True):
    """The Playground with Eva (when ai) on a fresh database; admin, editor and viewer may use Eva."""
    from examples.playground.app import build_app, playground_routes
    from examples.playground.migrate import configured_database
    folder.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv('EVLET_DATABASE', str(folder / 'eva.sqlite3'))
    database = configured_database()
    routes = playground_routes(8000)
    auth = LocalAuth(database, origins=routes.origins(), realms=routes.realms(), secure_cookies=False, security=Security())
    config = AI(enabled=True, provider=provider or Script(), models={'Standard': 'test-model', 'Fast': 'test-mini'}) if ai else None
    app = build_app(database, auth, routes=routes, ai=config)
    app.initialize()
    with app.database.transaction() as tx:
        for role in ('admin', 'editor', 'viewer'):
            tx.connection.execute('INSERT INTO evlet_users(username,password,role,allow_eva) VALUES (?,?,?,1) ON CONFLICT(username) '
                                  'DO UPDATE SET password=excluded.password, allow_eva=1', (role, hashed, role))
    if enabled:
        setting(app, 'eva.enabled', True)
        setting(app, 'eva.rates', RATES)
    return app


def setting(app, key, value):
    """Store a Controls setting directly, as an admin's change would."""
    with app.database.transaction() as tx:
        tx.connection.execute("INSERT INTO evlet_overrides(kind,key,value) VALUES ('setting',?,?) "
                              'ON CONFLICT(kind,key) DO UPDATE SET value=excluded.value', (key, json.dumps(value)))
        tx.connection.execute('UPDATE evlet_config SET version=version+1')


def send(person, text='Work', conversation=None):
    """Post a message without waiting. Returns (conversation id, response)."""
    if conversation is None:
        conversation = person('POST', '/api/_eva/conversations', {})[1]['id']
    return conversation, person('POST', f'/api/_eva/conversations/{conversation}/messages', {'text': text})


def ask(app, person, text, conversation=None, **extra):
    """Send a message and wait for Eva to finish. Returns (conversation id, run id, the stored conversation)."""
    if conversation is None:
        status, created, _ = person('POST', '/api/_eva/conversations', {})
        assert status == 201, created
        conversation = created['id']
    status, sent, _ = person('POST', f'/api/_eva/conversations/{conversation}/messages', {'text': text, **extra})
    assert status == 202, sent
    app.business.eva.wait(sent['run']['id'])
    return conversation, sent['run']['id'], person('GET', f'/api/_eva/conversations/{conversation}')[1]


def run_row(app, run):
    with app.database._connection() as connection:
        return dict(connection.run(qb.select('evlet_eva_runs').where(id=run)).one())


def wait_all(worker):
    with worker.lock:
        runs = list(worker.threads)
    for run in runs:
        worker.wait(run, 10)


# ---------- remote MCP and OAuth ----------

def raw(app, method, path, body=b'', headers=None, host=b'127.0.0.1:8000', address='127.0.0.1'):
    """One request with exactly these headers (no session or CSRF defaults)."""
    async def run():
        events = [{'type': 'http.request', 'body': body}]
        sent = []

        async def receive():
            return events.pop(0) if events else {'type': 'http.disconnect'}

        async def push(event):
            sent.append(event)
        route, _, query = path.partition('?')
        await app({'type': 'http', 'method': method, 'path': route, 'query_string': query.encode(), 'scheme': 'http',
                   'headers': [(b'host', host), *(headers or {}).items()], 'client': (address, 1234)}, receive, push)
        response = dict(sent[0]['headers'])
        content = b''.join(event.get('body', b'') for event in sent[1:])
        data = json.loads(content) if content and response.get(b'content-type', b'').startswith(b'application/json') else content
        return sent[0]['status'], data, response
    return asyncio.run(run())


def form(app, path, values, **kwargs):
    return raw(app, 'POST', path, urlencode(values).encode(), {b'content-type': b'application/x-www-form-urlencoded'}, **kwargs)


def register(app, uris=(CALLBACK,), **extra):
    return raw(app, 'POST', '/_/oauth/register', json.dumps({'client_name': 'Claude', 'redirect_uris': list(uris), **extra}).encode(),
               {b'content-type': b'application/json'})


def pkce():
    verifier = secrets.token_urlsafe(48)
    return verifier, base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()


def authorize_query(client_id, challenge, redirect=CALLBACK, **extra):
    return urlencode({'response_type': 'code', 'client_id': client_id, 'redirect_uri': redirect, 'code_challenge': challenge,
                      'code_challenge_method': 'S256', 'state': 'xyz', 'resource': ORIGIN + '/_/mcp', **extra})


def allow_mcp(app, value=True):
    """Allow MCP (Controls, Users) for everyone in the database."""
    with app.database.transaction() as tx:
        tx.connection.execute('UPDATE evlet_users SET allow_mcp=?', (int(value),))


def code_for(app, role='editor'):
    """An approved, unused authorization code exchange for a new client."""
    allow_mcp(app)
    _, registered, _ = register(app)
    verifier, challenge = pkce()
    approved = client(app, role)('POST', '/api/_oauth/authorize', {'query': authorize_query(registered['client_id'], challenge), 'approve': True})[1]
    code = parse_qs(urlsplit(approved['redirect']).query)['code'][0]
    return {'grant_type': 'authorization_code', 'code': code, 'redirect_uri': CALLBACK, 'client_id': registered['client_id'], 'code_verifier': verifier}


def connect(app, role='editor', allow_changes=True, person=None):
    """Register, approve on the consent page as role, and exchange the code. Returns (client_id, tokens, person)."""
    allow_mcp(app)
    status, registered, _ = register(app)
    assert status == 201, registered
    verifier, challenge = pkce()
    person = person or client(app, role)
    query = authorize_query(registered['client_id'], challenge)
    status, info, _ = person('GET', '/api/_oauth/authorize?' + query)
    assert status == 200 and info['client'] == 'Claude' and info['user'] == role, info
    status, approved, _ = person('POST', '/api/_oauth/authorize', {'query': query, 'approve': True, 'allow_changes': allow_changes})
    assert status == 200, approved
    params = {name: values[0] for name, values in parse_qs(urlsplit(approved['redirect']).query).items()}
    assert approved['redirect'].startswith(CALLBACK + '?') and params['state'] == 'xyz' and params['iss'] == ORIGIN
    status, tokens, headers = form(app, '/_/oauth/token', {'grant_type': 'authorization_code', 'code': params['code'], 'redirect_uri': CALLBACK,
                                                          'client_id': registered['client_id'], 'code_verifier': verifier})
    assert status == 200 and tokens['token_type'] == 'Bearer' and headers[b'cache-control'] == b'no-store', tokens
    return registered['client_id'], tokens, person


def approve(person, answer=True):
    """Answer every pending approval of this person, as they would in Settings, under AI."""
    pending = [item for item in person('GET', '/api/_tools/approvals')[1]['items'] if item['status'] == 'pending']
    assert pending
    for item in pending:
        assert person('POST', f"/api/_tools/approvals/{item['id']}", {'approve': answer})[0] == 200


def rpc(app, token, method, params=None, id=1):
    message = {'jsonrpc': '2.0', 'method': method, **({'id': id} if id is not None else {}), **({'params': params} if params is not None else {})}
    return raw(app, 'POST', '/_/mcp', json.dumps(message).encode(), {
        b'content-type': b'application/json', b'authorization': f'Bearer {token}'.encode(), b'accept': b'application/json, text/event-stream'})


def tool(app, token, name, arguments):
    status, data, _ = rpc(app, token, 'tools/call', {'name': name, 'arguments': arguments})
    assert status == 200, data
    return data['result']


def tools(app, token):
    return [entry['name'] for entry in rpc(app, token, 'tools/list')[1]['result']['tools']]


def mcp_settings(app, **values):
    """Change mcp.* settings in Controls as the admin."""
    changes = [{'kind': 'setting', 'key': 'mcp.' + name, 'value': value} for name, value in values.items()]
    status, data, _ = client(app)('POST', '/api/_controls/overrides', {'changes': changes})
    assert status == 200, data


# ---------- fake servers outside Evlet ----------

def serve(handler, kind=socketserver.ThreadingTCPServer, **state):
    """A loopback server on a free port with state set as attributes; stop() shuts it down."""
    # Fakes answer in several small writes: without TCP_NODELAY each waits for the client's delayed ACK.
    handler.disable_nagle_algorithm = True
    server = kind(('127.0.0.1', 0), handler)
    server.daemon_threads = True
    for name, value in state.items():
        setattr(server, name, value)
    thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
    thread.start()

    def stop():
        server.shutdown()
        server.server_close()
        thread.join(5)
    server.stop = stop
    server.port = server.server_address[1]
    return server


def silent():
    """A listening socket that never answers: connections wait in its backlog."""
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    sock.listen(8)
    return sock


def closed_port():
    return free_port()


TOKEN = re.compile(r'user=([^\x01]+)\x01auth=Bearer ([^\x01]+)\x01\x01')


class FakeSMTP(socketserver.StreamRequestHandler):
    """SMTP with PLAIN and XOAUTH2. Server state: logins {(user, password)}, tokens {access token},
    accept_any (every sign-in works), lines (commands, sign-ins decoded), messages [(user, text)]."""

    def handle(self):
        server = self.server
        write = lambda line: self.wfile.write(line.encode() + b'\r\n')  # noqa: E731
        write('220 fake.test ESMTP')
        data, lines, who = False, [], None
        while raw_line := self.rfile.readline():
            line = raw_line.decode().rstrip('\r\n')
            if data:
                if line == '.':
                    data = False
                    server.messages.append((who, '\n'.join(lines)))
                    write('250 queued')
                else:
                    lines.append(line)
                continue
            verb = line.split(' ')[0].upper()
            if verb == 'AUTH':
                mechanism, value = line.split(' ')[1:3]
                decoded = base64.b64decode(value).decode()
                server.lines.append(decoded)
                if mechanism.upper() == 'PLAIN':
                    _, user, password = decoded.split('\0')
                    ok = server.accept_any or (user, password) in server.logins
                else:
                    token = TOKEN.fullmatch(decoded)
                    user, ok = token and token[1], bool(token and token[2] in server.tokens)
                who = user if ok else None
                write('235 ok' if ok else '535 authentication failed')
                continue
            server.lines.append(line)
            if verb in ('EHLO', 'HELO'):
                write('250-fake.test')
                write('250 AUTH PLAIN XOAUTH2')
            elif verb in ('MAIL', 'RCPT', 'RSET', 'NOOP'):
                write('250 ok')
            elif verb == 'DATA':
                data, lines = True, []
                write('354 go ahead')
            elif verb == 'QUIT':
                write('221 bye')
                return
            else:
                write('502 not implemented')


class FakeIMAP(socketserver.StreamRequestHandler):
    """Read-only IMAP. Server state: logins, tokens, mail [(uid, bytes)], log (commands), bodies (uids fetched whole), validity."""

    def handle(self):
        server = self.server
        write = lambda line: self.wfile.write((line if isinstance(line, bytes) else line.encode()) + b'\r\n')  # noqa: E731
        write('* OK [CAPABILITY IMAP4rev1 AUTH=PLAIN AUTH=XOAUTH2] fake ready')
        while raw_line := self.rfile.readline():
            tag, _, rest = raw_line.decode().rstrip('\r\n').partition(' ')
            command, _, arguments = rest.partition(' ')
            command = command.upper()
            server.log.append(rest)
            if command == 'CAPABILITY':
                write('* CAPABILITY IMAP4rev1 AUTH=PLAIN AUTH=XOAUTH2')
                write(f'{tag} OK done')
            elif command == 'LOGIN':
                user, _, password = arguments.partition(' ')
                ok = (user.strip('"'), password.strip('"')) in server.logins
                write(f'{tag} OK logged in' if ok else f'{tag} NO [AUTHENTICATIONFAILED] Invalid credentials')
            elif command == 'AUTHENTICATE':
                write('+ ')
                token = TOKEN.fullmatch(base64.b64decode(self.rfile.readline().strip()).decode())
                write(f'{tag} OK signed in' if token and token[2] in server.tokens else f'{tag} NO [AUTHENTICATIONFAILED] Invalid token')
            elif command == 'EXAMINE':
                uids = [uid for uid, _ in server.mail]
                write(f'* {len(uids)} EXISTS')
                write(f'* OK [UIDVALIDITY {server.validity}] ok')
                write(f'* OK [UIDNEXT {max(uids, default=0) + 1}] ok')
                write(f'{tag} OK [READ-ONLY] done')
            elif command == 'UID':
                self.uid(tag, arguments, write)
            elif command == 'LOGOUT':
                write('* BYE')
                write(f'{tag} OK bye')
                return
            else:
                write(f'{tag} BAD unknown')

    def uid(self, tag, arguments, write):
        server = self.server
        verb, _, rest = arguments.partition(' ')
        if verb.upper() == 'SEARCH':
            uids = [uid for uid, _ in server.mail]
            if rest.upper().startswith('UID '):
                first = int(rest.split(' ')[1].split(':')[0])
                uids = [uid for uid in uids if uid >= first] or uids[-1:]
            write('* SEARCH ' + ' '.join(map(str, uids)))
            write(f'{tag} OK done')
            return
        wanted, _, parts = rest.partition(' ')
        for sequence, (uid, message) in enumerate(server.mail, 1):
            if str(uid) not in wanted.split(','):
                continue
            if 'HEADER.FIELDS' in parts:
                head = message.split(b'\n\n', 1)[0].replace(b'\r\n', b'\n').split(b'\n')
                names = (b'FROM', b'TO', b'CC', b'SUBJECT', b'MESSAGE-ID', b'IN-REPLY-TO', b'REFERENCES')
                data = b'\r\n'.join(line for line in head if line.split(b':')[0].upper() in names) + b'\r\n\r\n'
                meta = f'* {sequence} FETCH (UID {uid} RFC822.SIZE {len(message)} BODY[HEADER.FIELDS (FROM)] {{{len(data)}}}'
            else:
                server.bodies.append(uid)
                data = message
                meta = f'* {sequence} FETCH (UID {uid} BODY[] {{{len(data)}}}'
            write(meta)
            self.wfile.write(data)
            write(')')
        write(f'{tag} OK done')


def smtp_server(logins=(), tokens=None, accept_any=False):
    return serve(FakeSMTP, logins=set(logins), tokens=set() if tokens is None else tokens, accept_any=accept_any, lines=[], messages=[])


def imap_server(logins=(), tokens=None, mail=None):
    return serve(FakeIMAP, logins=set(logins), tokens=set() if tokens is None else tokens, mail=[] if mail is None else mail,
                 log=[], bodies=[], validity=7)


class FakeOAuth(BaseHTTPRequestHandler):
    """An OAuth provider's token and revoke endpoints for client-1 / provider-secret-3a9, checking PKCE."""

    def log_message(self, *args):
        pass

    def do_POST(self):
        server = self.server
        body = parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode())
        values = {name: items[0] for name, items in body.items()}
        server.requests.append(values)

        def reply(status, payload):
            content = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(content)))
            self.end_headers()
            self.wfile.write(content)
        if self.path == '/revoke':
            server.revoked.add(values.get('token'))
            return reply(200, {})
        if server.client_error:
            return reply(401, {'error': server.client_error})
        if (values.get('client_id'), values.get('client_secret')) != ('client-1', 'provider-secret-3a9'):
            return reply(401, {'error': 'invalid_client'})
        if values.get('grant_type') == 'authorization_code':
            code = server.codes.pop(values.get('code'), None)
            verifier = values.get('code_verifier', '')
            expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
            if code is None or code['redirect_uri'] != values.get('redirect_uri') or code['challenge'] != expected:
                return reply(400, {'error': 'invalid_grant'})
        elif values.get('grant_type') == 'refresh_token':
            if values.get('refresh_token') not in server.refresh or values['refresh_token'] in server.revoked:
                return reply(400, {'error': 'invalid_grant'})
        else:
            return reply(400, {'error': 'unsupported_grant_type'})
        server.issued += 1
        access, refresh = f'access-{server.issued}', f'refresh-{server.issued}'
        server.tokens.add(access)
        server.refresh.add(refresh)
        claims = base64.urlsafe_b64encode(json.dumps({'email': 'editor@acme.test', 'aud': 'client-1'}).encode()).rstrip(b'=').decode()
        reply(200, {'access_token': access, 'refresh_token': refresh, 'expires_in': server.expires_in, 'token_type': 'Bearer',
                    'id_token': f'e30.{claims}.sig'})


def oauth_server(tokens):
    return serve(FakeOAuth, ThreadingHTTPServer, tokens=tokens, codes={}, refresh=set(), revoked=set(), requests=[],
                 issued=0, expires_in=3600, client_error=None)


# ---------- personal mailboxes ----------

APP_PASSWORD = 'imap-app-password-55e1'


def message(uid, sender, subject, *, to='editor@acme.test', body='Hello', reply_to=None):
    """(uid, raw bytes) of a plain message with Message-ID <m{uid}@mail.test>."""
    from email.message import EmailMessage
    item = EmailMessage()
    item['From'], item['To'], item['Subject'], item['Message-ID'] = sender, to, subject, f'<m{uid}@mail.test>'
    if reply_to:
        item['In-Reply-To'] = reply_to
    item.set_content(body)
    return uid, bytes(item)


def mailbox_models():
    """Models that opt in to mail matching in different ways, and two that don't."""
    from evlet import Activity, Email, Integer, Mail, Model
    from evlet import Text as TextField
    every = Rule(('read', 'create', 'update', 'delete'))
    own = lambda user: {'owner': user.id}  # noqa: E731

    class Customer(Model):
        permissions = {'admin': every, 'editor': Rule(('read', 'create', 'update')), 'viewer': Rule(('read',))}
        title = TextField(default='')
        email = Email()

        class Meta:
            activity = Activity()
            mail = Mail(match=('email',), kind='customer')

    class Contact(Model):
        permissions = {'admin': every, 'editor': Rule(('read', 'create', 'update'), scope=own), 'viewer': Rule(('read',), scope=own)}
        title = TextField(default='')
        email = Email()
        owner = Integer(default=0)

        class Meta:
            activity = Activity()
            mail = Mail(match=('email',), kind='contact')

    class Lead(Model):
        permissions = {'admin': every, 'editor': Rule(('read', 'create', 'update')), 'viewer': Rule(('read',), read_fields=('title',))}
        title = TextField(default='')
        email = Email()

        class Meta:
            activity = Activity()
            mail = Mail(match='email', kind='lead')

    class Supplier(Model):
        permissions = {'admin': every, 'editor': Rule(('read',)), 'viewer': Rule(('read',))}
        title = TextField(default='')
        email = Email()

        class Meta:
            activity = Activity()
            mail = Mail(match=('email',))

    class Partner(Model):
        """An Email field without Meta.mail: mail never matches it."""
        permissions = {'admin': every, 'editor': Rule(('read',)), 'viewer': Rule(('read',))}
        email = Email()

    class Deal(Model):
        """No Email field: mail sent from a deal is kept in its Activity."""
        permissions = {'admin': every, 'editor': Rule(('read', 'create', 'update')), 'viewer': Rule(('read',))}
        title = TextField(default='')

        class Meta:
            activity = Activity()
    return {model.__name__: model for model in (Customer, Contact, Lead, Supplier, Partner, Deal)}


MAIL_MODELS = None


def mailbox_app(path):
    """An app with the mailbox models, admin, editor and viewer; app.ids are user ids, app.records record ids, app.models the models."""
    from evlet import Database, JobQueue, Registry
    global MAIL_MODELS
    if MAIL_MODELS is None:
        MAIL_MODELS = mailbox_models()
    models = MAIL_MODELS
    database = Database(path, Registry(*models.values()))
    app = start(database, jobs=JobQueue(database, []))
    admin = client(app)
    for role in ('editor', 'viewer'):
        assert admin('POST', '/api/auth/users', {'username': role, 'password': PASSWORD, 'role': role})[0] == 201
    with database._connection() as connection:
        app.ids = {row[1]: row[0] for row in connection.execute('SELECT id, username FROM evlet_users')}
    with database.transaction() as tx:
        app.records = {
            'customer': tx.create(models['Customer'], title='Acme', email='Buyer@Acme.test').id,
            'mine': tx.create(models['Contact'], title='Mina', email='mina@acme.test', owner=app.ids['editor']).id,
            'other': tx.create(models['Contact'], title='Omar', email='omar@acme.test', owner=app.ids['admin']).id,
            'lead': tx.create(models['Lead'], title='Lina', email='lina@lead.test').id,
            'supplier': tx.create(models['Supplier'], title='Parts', email='sales@parts.test').id,
            'deal': tx.create(models['Deal'], title='Big order').id,
            'partner': tx.create(models['Partner'], email='hello@partner.test').id,
        }
    app.models = models
    return app


def switch(app, on):
    assert client(app)('POST', '/api/_controls/overrides', {'changes': [{'kind': 'setting', 'key': 'mail.personal', 'value': on}]})[0] == 200


def drain(app):
    while app.business.jobs.run_one():
        pass


def links(app):
    """Messages copied from mailboxes: Activity `message` entries, without their mailbox bookkeeping."""
    with app.database._connection() as connection:
        rows = connection.execute("SELECT model, record_id, data FROM evlet_activity WHERE kind='message' ORDER BY id").fetchall()
    return [(row['model'], row['record_id'], {name: value for name, value in json.loads(row['data']).items() if name not in ('source', 'field')})
            for row in rows]


def entries(person, model, record_id):
    """The message entries of a record's Activity, as that person sees them."""
    return person('GET', f'/api/{model}/{record_id}/activity?kind=message')


def stored(app):
    """Every mailbox-related row, as text."""
    tables = ('evlet_mailboxes', 'evlet_mail_states', 'evlet_mail_links', 'evlet_activity', 'evlet_jobs', 'evlet_audit', 'evlet_connectors')
    with app.database._connection() as connection:
        return json.dumps([[{name: (bytes(value).hex() if isinstance(value, (bytes, memoryview)) else value) for name, value in dict(row).items()}
                            for row in connection.execute(f'SELECT * FROM {table}')] for table in tables])


def mailbox_id(app):
    with app.database._connection() as connection:
        return connection.execute("SELECT id FROM evlet_mailboxes WHERE address='editor@acme.test'").fetchone()[0]


def page_of(app, role='editor'):
    return client(app, role)('GET', '/api/_settings/me/mailbox')[1]['mailbox']


def person(app, role='editor'):
    from evlet.auth import User
    return User(app.ids[role], role, role)


# ---------- a live tenant server for the connector ----------

class Live:
    def __init__(self, catalog, apps, port, hashed, stop):
        self.catalog, self.apps, self.port, self.hashed, self.stop = catalog, apps, port, hashed, stop

    def url(self, slug='alpha'):
        return f'http://{slug}.localhost:{self.port}'

    def signed(self, slug='alpha', role='admin', username=None):
        from evlet import HTTPClient
        return HTTPClient(self.url(slug)).login(username or role, PASSWORD)

    def project_path(self, slug='alpha'):
        from examples.playground.models import Project
        project, = self.apps[slug].database.list(Project, filters={'title': slug})
        return f'/api/project/{project.id}'

    def add_person(self, role, slug='alpha'):
        """A new account of this role on that tenant; returns its username."""
        username = f'{role}-{secrets.token_hex(4)}'
        with self.apps[slug].database.transaction() as tx:
            tx.connection.execute('INSERT INTO evlet_users(username,password,role,allow_mcp) VALUES (?,?,?,1)', (username, self.hashed, role))
        return username

    def approve(self, role='admin', slug='alpha', username=None):
        """The person approves the changes an assistant asked for, from their own browser session."""
        person = self.signed(slug, role, username)
        pending = [item for item in person.get('/api/_tools/approvals')['items'] if item['status'] == 'pending']
        assert pending
        for item in pending:
            person.request('POST', f"/api/_tools/approvals/{item['id']}", {'approve': True})


def serve_asgi(app, port):
    """Serve an ASGI app with uvicorn on 127.0.0.1:port in a thread of this process; returns stop()."""
    import uvicorn
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, proxy_headers=False, log_level='warning'))
    thread = threading.Thread(target=server.run, name='uvicorn-test-server', daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert thread.is_alive() and time.monotonic() < deadline, 'The test server did not start'
        time.sleep(0.01)

    def stop():
        server.should_exit = True
        thread.join(10)
    return stop


def start_live(root, hashed):
    from evlet import Policy, TenantApplication, TenantRegistry
    from examples.playground.models import Customer, Project
    from examples.playground.tenants import tenant_app
    port = free_port()
    catalog = TenantRegistry.create(root / 'tenants', development=True, ports=(port,))
    apps = {}
    for slug in ('alpha', 'beta', 'gamma'):
        tenant = catalog.create_tenant(slug, slug.title(), slug + '.localhost')
        tenant.database_path.parent.mkdir(parents=True)
        tenant.database_path.touch()
        app = apps[slug] = tenant_app(tenant)
        app.initialize()
        with app.database.transaction() as tx:
            for role in ('admin', 'viewer', 'editor'):
                tx.connection.execute('INSERT INTO evlet_users(username,password,role,allow_mcp) VALUES (?,?,?,1) ON CONFLICT(username) '
                                      'DO UPDATE SET password=excluded.password, allow_mcp=1', (role, hashed, role))
            tx.connection.execute("INSERT INTO evlet_overrides(kind,key,value) VALUES ('setting','mcp.allow_writes','true')")
            tx.connection.execute('UPDATE evlet_config SET version=version+1')
        app.database.create(Project, title=slug)
        catalog.set_active(slug, True)

    def factory(tenant):
        app = tenant_app(tenant)
        app.business.policy = Policy(app.registry, rules={
            ('viewer', Customer): Rule(read_fields=('customer_name',), scope=lambda user: {'active': True}),
            ('editor', Customer): Rule(operations=('read', 'update'), read_fields=('customer_name',), write_fields=('customer_name',),
                                       scope=lambda user: {'active': True}),
        })
        return app
    stop_server = serve_asgi(TenantApplication(TenantRegistry(catalog.root), factory), port)

    def stop():
        stop_server()
        for app in apps.values():
            app.database.close()
    return Live(catalog, apps, port, hashed, stop)


def start_wire():
    from evlet import HTTPClient
    from evlet.connector import MAX_RESPONSE
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            requests.append((self.path, self.headers.get('Cookie')))
            if self.path == '/api/redirect':
                self.send_response(302)
                self.send_header('Location', '/capture')
                self.end_headers()
                return
            bodies = {'/api/duplicate': b'{"value":1,"value":2}', '/api/nonfinite': b'{"value":NaN}',
                      '/api/array': b'[]', '/api/oversized': b' ' * (MAX_RESPONSE + 1), '/api/text': b'{}'}
            content = bodies.get(self.path, b'{}')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html' if self.path == '/api/text' else 'application/json')
            self.send_header('Content-Length', str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def do_POST(self):
            requests.append((self.path, self.headers.get('Cookie')))
            self.rfile.read(int(self.headers.get('Content-Length', '0')))
            # A lost reply after the application may have accepted a write.
            self.connection.shutdown(socket.SHUT_RDWR)
            self.connection.close()
    server = serve(Handler, ThreadingHTTPServer)
    client = HTTPClient(f'http://alpha.localhost:{server.port}', cookie='evlet_session=' + 'a' * 43, csrf='b' * 64)
    return client, requests, server.stop
