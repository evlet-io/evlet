"""Signed requests from Evlet Cloud (docs/operations/server-agent.md#signed-requests).

Cloud keeps an Ed25519 private key; the server knows only the public key, as `ed25519:<base64url of 32 bytes>`. Every
Cloud request carries `Authorization: EvletSig <compact JWS>` (EdDSA) whose claims bind it to this server (aud), the
method and full URL (htm, htu), the body (bh), a short lifetime (iat, exp) and a one-time id (jti). Verified with
`cryptography`, already a dependency.

SignedRequests wraps the agent's or a project endpoint's ASGI application: a signed request to /api/_services/*,
/_/mcp or /api/_tools/* runs as the owner with the Tool Engine origin `cloud`, so approvals and the Tool log apply.
"""

import asyncio
import base64
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import secrets
import threading
import time

logger = logging.getLogger('evlet.signing')

SCHEME = 'EvletSig'
KEY_TEXT = re.compile(r'ed25519:([A-Za-z0-9_-]{43})')
MAX_LIFETIME = 60
SKEW = 30
BODY_LIMIT = 1024 * 1024
GUARDED = ('/api/_services/', '/api/_tools/', '/_/mcp')


class Refused(Exception):
    """A signed request that is not accepted; the message is the reason for the log, never sent to the caller."""


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def unb64(text):
    if not isinstance(text, str) or not re.fullmatch(r'[A-Za-z0-9_-]*', text):
        raise ValueError('not base64url')
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


def public_key(text):
    """The Ed25519 public key of `ed25519:<base64url>`. Raises ValueError for anything else."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    match = KEY_TEXT.fullmatch(text.strip()) if isinstance(text, str) else None
    if match is None:
        raise ValueError('A key is ed25519: followed by the base64url of its 32 bytes')
    return Ed25519PublicKey.from_public_bytes(unb64(match[1]))


def key_text(key):
    """`ed25519:...` of a public or private Ed25519 key."""
    from cryptography.hazmat.primitives import serialization
    public = key.public_key() if hasattr(key, 'public_key') else key
    return 'ed25519:' + b64(public.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))


def key_id(text):
    """A short id for a public key: the first 12 characters of the base64url SHA-256 of its text."""
    return b64(hashlib.sha256(text.encode('ascii')).digest())[:12]


# ---------- a key pair of our own ----------

def make_key(path):
    """Make an Ed25519 private key at path (0600) when there is none, and return it."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    path = Path(path)
    if path.is_file():
        return load_key(path)
    key = Ed25519PrivateKey.generate()
    data = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'wb') as file:
        file.write(data)
    return key


def load_key(path):
    from cryptography.hazmat.primitives import serialization
    return serialization.load_pem_private_key(Path(path).read_bytes(), password=None)


def body_hash(body):
    return b64(hashlib.sha256(body or b'').digest())


def sign(private, *, kid, aud, method, url, body=b'', lifetime=MAX_LIFETIME, now=None, jti=None):
    """The `Authorization` value of a signed request: what Evlet Cloud sends, and the agent when it calls Cloud."""
    now = int(time.time() if now is None else now)
    header = {'alg': 'EdDSA', 'typ': 'JWT', 'kid': kid}
    claims = {'aud': aud, 'htm': method.upper(), 'htu': url, 'bh': body_hash(body), 'iat': now, 'exp': now + lifetime,
              'jti': jti or secrets.token_urlsafe(16)}
    signing_input = b64(json.dumps(header, separators=(',', ':')).encode()) + '.' + b64(json.dumps(claims, separators=(',', ':')).encode())
    return f'{SCHEME} {signing_input}.{b64(private.sign(signing_input.encode("ascii")))}'


# ---------- verifying ----------

class Replays:
    """jti values seen, each kept until its exp plus the skew; a repeat is refused."""

    def __init__(self):
        self.seen, self.lock = {}, threading.Lock()

    def first(self, jti, until):
        now = time.time()
        with self.lock:
            for old in [item for item, expires in self.seen.items() if expires < now]:
                del self.seen[old]
            if jti in self.seen:
                return False
            self.seen[jti] = until + SKEW
            return True


def verify(value, *, keys, audience, method, url, body, replays, now=None):
    """Check `EvletSig <JWS>` against keys ({kid: `ed25519:...`}). Returns the claims; raises Refused with the reason."""
    from cryptography.exceptions import InvalidSignature
    if not value.startswith(SCHEME + ' '):
        raise Refused('not an EvletSig authorization')
    parts = value[len(SCHEME) + 1:].strip().split('.')
    if len(parts) != 3:
        raise Refused('not a compact JWS')
    try:
        header, claims, signature = json.loads(unb64(parts[0])), json.loads(unb64(parts[1])), unb64(parts[2])
    except (ValueError, UnicodeError):
        raise Refused('the JWS does not decode') from None
    if not isinstance(header, dict) or not isinstance(claims, dict) or header.get('alg') != 'EdDSA' or set(header) - {'alg', 'typ', 'kid'}:
        raise Refused('the header is not EdDSA')
    kid = header.get('kid')
    if not isinstance(kid, str) or kid not in keys:
        raise Refused(f'unknown or revoked key {kid!r}')
    try:
        public_key(keys[kid]).verify(signature, (parts[0] + '.' + parts[1]).encode('ascii'))
    except (InvalidSignature, ValueError):
        raise Refused(f'bad signature for key {kid}') from None
    now = int(time.time() if now is None else now)
    iat, exp = claims.get('iat'), claims.get('exp')
    if type(iat) is not int or type(exp) is not int or not 0 < exp - iat <= MAX_LIFETIME:
        raise Refused('iat and exp must be numbers at most 60 s apart')
    if now + SKEW < iat or now - SKEW > exp:
        raise Refused('expired or not yet valid')
    if claims.get('aud') != audience:
        raise Refused(f'aud {claims.get("aud")!r} is not {audience}')
    if claims.get('htm') != method.upper() or claims.get('htu') != url:
        raise Refused(f'signed for {claims.get("htm")} {claims.get("htu")}, sent as {method} {url}')
    if claims.get('bh') != body_hash(body):
        raise Refused('the body does not match its hash')
    jti = claims.get('jti')
    if not isinstance(jti, str) or not 8 <= len(jti) <= 128:
        raise Refused('no jti')
    if not replays.first(jti, exp):
        raise Refused(f'replayed jti {jti}')
    return claims


def request_url(scope, secure):
    """The full URL of the request as the caller sent it: https behind Caddy, http on loopback in development."""
    headers = dict(scope.get('headers') or ())
    host = headers.get(b'host', b'').decode('latin-1')
    query = scope.get('query_string', b'').decode('latin-1')
    return f'{"https" if secure else "http"}://{host}{scope["path"]}' + (f'?{query}' if query else '')


# ---------- the ASGI wrapper ----------

class SignedRequests:
    """Accept signed requests (and API keys on /_/mcp) in front of a level's ASGI application.

    level() answers {'keys': {kid: text}, 'audience', 'secure', 'owner', 'tokens', 'password', 'identity'} for each
    request, read from the level's settings, so a revoked key or a mode turned off counts from the next request."""

    def __init__(self, app, level, business):
        self.app, self.level, self.business = app, level, business
        self.replays = Replays()

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get('headers') or ())
        authorization = headers.get(b'authorization', b'').decode('latin-1')
        path = scope['path']
        level = await asyncio.to_thread(self.level)
        if path == '/api/auth/login' and not level.get('password', True):
            await respond(send, 403, {'error': 'Password sign-in is off for this server'})
            return
        signed = authorization.startswith(SCHEME + ' ')
        keyed = authorization.lower().startswith('bearer evk_')
        if keyed and not level.get('tokens', True):
            await respond(send, 401, {'error': 'API tokens are off for this server'})
            return
        identity = path == '/_/agent/identity' and level.get('identity') is not None
        if not (signed and (path.startswith(GUARDED) or identity)) and not (keyed and path == '/_/mcp'):
            if signed or identity:
                await respond(send, 401 if signed else 404, {'error': 'Unauthorized' if signed else 'Route not found'})
                return
            await self.app(scope, receive, send)
            return
        body = bytearray()
        while True:
            message = await receive()
            body.extend(message.get('body', b''))
            if len(body) > BODY_LIMIT:
                await respond(send, 413, {'error': 'Request body too large'})
                return
            if not message.get('more_body'):
                break
        body = bytes(body)
        business = self.business()
        try:
            if signed:
                await asyncio.to_thread(verify, authorization, keys=level['keys'], audience=level['audience'], method=scope['method'],
                                        url=request_url(scope, level['secure']), body=body, replays=self.replays)
                user = await asyncio.to_thread(cloud_user, business, level['owner'])
            else:
                from ..auth import AccessError
                try:
                    user = await asyncio.to_thread(business.auth.key_session, scope)
                except AccessError as exc:
                    await respond(send, exc.status, {'error': exc.message})
                    return
        except Refused as exc:
            logger.warning('Refused a signed request to %s %s: %s', scope['method'], path, exc)
            await respond(send, 401, {'error': 'Unauthorized'})
            return
        if identity:
            await respond(send, 200, await asyncio.to_thread(level['identity']))
            return
        if path == '/_/mcp':
            status, result = await asyncio.to_thread(mcp, business, scope, user, body)
            await respond(send, status, result)
            return
        if path.startswith('/api/_services/'):
            status, result = await asyncio.to_thread(service, business, scope, user, body)
            await respond(send, status, result)
            return
        # /api/_tools/*: the Tool Engine's own routes, as the owner with origin cloud.
        # The signature stands in for the request protection header a browser session sends.
        inner = {**scope, 'evlet.assistant': user,
                 'headers': [*((key, value) for key, value in scope.get('headers', []) if key not in (b'authorization', b'x-evlet-request')),
                             (b'x-evlet-request', b'1')]}
        sent = False

        async def replay():
            nonlocal sent
            if sent:
                return {'type': 'http.disconnect'}
            sent = True
            return {'type': 'http.request', 'body': body}
        await self.app(inner, replay, send)


async def respond(send, status, value):
    data = json.dumps(value, default=str).encode()
    await send({'type': 'http.response.start', 'status': status, 'headers': [
        (b'content-type', b'application/json'), (b'cache-control', b'no-store'), (b'content-length', str(len(data)).encode())]})
    await send({'type': 'http.response.body', 'body': data})


def cloud_user(business, owner):
    """The owner, acting through Evlet Cloud: the Tool Engine origin cloud, writes allowed (each still asks)."""
    from .. import qb
    from ..auth import KeyAccess, User
    with business.database._connection() as connection:
        row = connection.run(qb.select('evlet_users', 'id', 'username', 'role').where(username=owner, active=1)).one()
    if row is None:
        raise Refused(f'the owner {owner} has no active account')
    return User(row['id'], row['username'], row['role'], (), access=KeyAccess(True, None, None, None, 'cloud'))


def service(business, scope, user, body):
    """/api/_services/<name> through the Tool Engine's call_service: approvals and the Tool log apply."""
    from urllib.parse import parse_qs
    from ..connector import ConnectorError
    from ..tools import ApprovalNeeded
    name = scope['path'].removeprefix('/api/_services/')
    try:
        if scope['method'] == 'GET':
            query = parse_qs(scope.get('query_string', b'').decode('ascii'), keep_blank_values=True, max_num_fields=32)
            arguments = {key: values[0] for key, values in query.items()}
        else:
            arguments = json.loads(body or b'{}')
        if not isinstance(arguments, dict):
            raise ValueError
    except (ValueError, UnicodeError):
        return 400, {'error': 'Send the arguments as a JSON object'}
    try:
        return 200, business.tools.execute(user, 'call_service', {'service': name, 'arguments': arguments}, scope)
    except ApprovalNeeded as exc:
        return 202, {'approval': exc.approval, 'error': 'This change needs the owner\'s approval before it runs.'}
    except ConnectorError as exc:
        return exc.status, exc.public()


def mcp(business, scope, user, body):
    """One MCP JSON-RPC message for a signed request or an API key, through the Tool Engine like a connected assistant."""
    from ..assistants import LocalClient, RemoteServer
    from ..connector import strict_json
    from ..mcp import MCPServer
    try:
        message = strict_json(body)
    except (ValueError, UnicodeError, RecursionError):
        return 400, MCPServer.error(None, -32700, 'Invalid JSON')
    if not isinstance(message, dict):
        return 400, MCPServer.error(None, -32600, 'Send one JSON-RPC message per request')
    server = RemoteServer(LocalClient(business, scope, user), {'allow_changes': 1})
    if message.get('method') == 'initialize':
        server.state = 'new'
    output = server.message(message)
    return (202, None) if output is None else (200, output)
