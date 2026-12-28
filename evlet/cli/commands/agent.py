"""evlet agent: the server agent, one per server above the projects (docs/operations/server-agent.md).

The agent commands take no project; --root is the agent's folder (/srv/evlet, or EVLET_AGENT_ROOT).
"""

import argparse
import json


def add_agent(commands):
    agent = commands.add_parser('agent', help='The server agent: set it up, serve it, and manage its credentials')
    agent.add_argument('--root', help='The agent folder (default /srv/evlet, or EVLET_AGENT_ROOT)')
    agent.add_argument('--no-link', action='store_true', help='Do not print a one-time sign-in link at startup')
    actions = agent.add_subparsers(dest='agent_command', metavar='ACTION')

    setup = actions.add_parser('setup', help='Make the agent folder, agent.json and agent.sqlite3; with --host also its unit and Caddy site')
    setup.add_argument('--host', help='The public hostname the agent answers on, behind Caddy')
    setup.add_argument('--port', type=int, help='The loopback port (default 7990)')
    setup.add_argument('--user', help='The user id of the owner account (default admin)')
    setup.add_argument('--project-hosts', help="The endpoint host of each new project, such as '{id}.p.example.com'")
    setup.add_argument('--hosting', choices=('standard', 'shared'),
                       help='shared: every project in shared-hosting mode (instances refuse loopback and private addresses)')
    setup.add_argument('--pub-key', help='Trust this Evlet Cloud public key (ed25519:...) for signed requests; no password is asked')
    setup.add_argument('--service-user', help='The account the systemd unit runs as (default: you)')
    setup.add_argument('--apply', action='store_true', help='Run the printed sudo steps, each shown first')

    actions.add_parser('status', help='Host, sign-in modes, projects and their state')

    password = actions.add_parser('password', help='Set, reset or turn off the owner password (server shell only)')
    password.add_argument('password_action', choices=('set', 'reset', 'off'))
    password.add_argument('--user', help='The owner user id (default: the one in agent.json)')

    sessions = actions.add_parser('sessions', help='List or end the owner\'s sessions')
    sessions.add_argument('sessions_action', choices=('list', 'revoke'))
    sessions.add_argument('id', nargs='?', help='The session id from evlet agent sessions list')
    sessions.add_argument('--all', action='store_true', help='End every session')

    actions.add_parser('link', help='Print a one-time sign-in link for the owner (15 minutes)')

    token = actions.add_parser('token', help='API tokens for scripts: create (shown once), list or revoke')
    token.add_argument('token_action', choices=('create', 'list', 'revoke'))
    token.add_argument('id', nargs='?', help='The token id to revoke')
    token.add_argument('--label', help='What the token is for, such as ci')
    token.add_argument('--expires', help='It stops working after this long: 90d, 12h or 30m')

    keys = actions.add_parser('keys', help='Public keys whose signed requests the agent accepts (Evlet Cloud)')
    keys.add_argument('keys_action', choices=('list', 'add', 'revoke'))
    keys.add_argument('value', nargs='?', help='add: the key, ed25519:...; revoke: its id')
    keys.add_argument('--label', help='Whose key it is')

    remove = actions.add_parser('remove', help='Remove the agent; projects are kept')
    remove.add_argument('--apply', action='store_true', help='Run the printed sudo steps, each shown first')
    remove.add_argument('--stop-projects', action='store_true', help='Remove it even while projects run (they stop)')
    for command in actions.choices.values():
        command.add_argument('--root', default=argparse.SUPPRESS, help='The agent folder')


def ask_new_password(prompt='Choose a password for the agent owner.'):
    import getpass
    import sys
    if not sys.stdin.isatty():
        raise ValueError('Run the command in a terminal to choose a password; it is never passed on the command line')
    print(prompt)
    password = getpass.getpass('Password: ')
    if password != getpass.getpass('Repeat the password: '):
        raise ValueError('The two passwords differ. Nothing was changed')
    return password


def run_agent(args, context):
    from .. import agent
    root = agent.check_root(args.root or agent.default_root())
    command = args.agent_command
    if command == 'setup':
        agent.setup(root, host=args.host, port=args.port, user=args.user, project_hosts=args.project_hosts,
                    ask_password=None if args.pub_key else ask_new_password, apply=args.apply, account=args.service_user,
                    pub_key=args.pub_key, hosting=args.hosting)
        return
    if command is None:
        agent.serve(root, link=not args.no_link)
        return
    if command == 'status':
        found = agent.ask_running(root, '/_/agent/control/status')
        print(json.dumps(found if found is not None else {**agent.status(root), 'running': False}, indent=2, default=str))
        return
    if command == 'password':
        if args.password_action == 'set':
            agent.set_password(root, ask_new_password('Choose a new password for the agent owner.'), args.user)
            print('Password set. Every session of the owner ended.')
        elif args.password_action == 'reset':
            print('The password is cleared and every session ended. Open this link once, within 15 minutes, to sign in '
                  'and choose a new one:\n  ' + agent.reset_password(root, args.user))
        else:
            agent.password_off(root)
            print('Password sign-in is off; every session ended. Turn it on again with evlet agent password set.')
        return
    if command == 'sessions':
        if args.sessions_action == 'list':
            for item in agent.sessions(root):
                print(f'{item["id"]}  {item["user"]}  expires {item["expires"]}')
            return
        if args.all:
            agent.end_all_sessions(root)
            print('Every session ended.')
        elif not args.id:
            raise ValueError('Give a session id from evlet agent sessions list, or --all')
        elif agent.revoke_session(root, args.id):
            print(f'Session {args.id} ended.')
        else:
            raise ValueError(f'No session {args.id}. evlet agent sessions list shows them')
        return
    if command == 'link':
        if not agent.read_settings(root)['auth']['password']:
            raise ValueError('Password sign-in is off for this agent, so sign-in links are too')
        print('Sign in as the agent owner (works once, for 15 minutes):\n  ' + agent.sign_in_link(root))
        return
    if command == 'token':
        if args.token_action == 'create':
            token = agent.create_token(root, args.label, args.expires)
            print('The token, shown once. Send it as Authorization: Bearer <token>:\n  ' + token)
        elif args.token_action == 'list':
            for item in agent.tokens(root):
                print(f'{item["id"]}  {item["prefix"]}  {item["label"]}  expires {item["expires"] or "never"}  last used {item["last_used"] or "never"}')
        else:
            if not args.id:
                raise ValueError('Give the token id from evlet agent token list')
            agent.revoke_token(root, args.id)
            print(f'Token {args.id} revoked; it is refused from the next request.')
        return
    if command == 'keys':
        if args.keys_action == 'list':
            for item in agent.read_settings(root)['keys']:
                print(f'{item["id"]}  {item["label"]}  added {item["added"]}  {item["key"]}')
        elif args.keys_action == 'add':
            if not args.value:
                raise ValueError('Give the key: ed25519:...')
            print(f'Key {agent.add_key(root, args.value, args.label or "")} trusted, also by every project of this agent.')
        else:
            if not args.value:
                raise ValueError('Give the key id from evlet agent keys list')
            agent.revoke_signing_key(root, args.value)
            print(f'Key {args.value} revoked here and in every project; its signed requests are refused from the next one.')
        return
    if command == 'remove':
        agent.remove(root, apply=args.apply, stop_projects=args.stop_projects)
        return


COMMANDS = {'agent': (add_agent, run_agent)}
