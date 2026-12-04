"""evlet archives: list the archived projects and instances, restore one, or trash one for good (the shell only)."""

import sys


def add_archives(commands):
    archives = commands.add_parser(
        'archives', help='List archived projects and instances, restore one, or remove one for good',
        description='evlet archives lists the archive root (EVLET_ARCHIVES, else ~/evlet-archives). evlet archives restore ID '
                    'moves one back; evlet archives trash ID removes it for good, the only permanent delete in Evlet. '
                    'ID is the full 13-character id or an unambiguous prefix; names are not accepted.')
    archives.add_argument('--restore', metavar='ID', help='The same as evlet archives restore ID')
    archives.add_argument('--trash', metavar='ID', help='The same as evlet archives trash ID')
    archives.add_argument('--json', action='store_true', help='Print the list as JSON')
    archives.add_argument('--to', metavar='PATH', help='With --restore: restore here instead of where it came from')
    archives.add_argument('--yes', metavar='ID', help='With --trash: remove without asking; give the full id to confirm')
    verbs = archives.add_subparsers(dest='verb', metavar='{restore,trash}')
    restore = verbs.add_parser('restore', help='Move an archived project or instance back')
    restore.add_argument('id', metavar='ID')
    restore.add_argument('--to', metavar='PATH', help='Restore here instead of where it came from')
    trash = verbs.add_parser('trash', help='Remove an archive for good; asks you to type its id')
    trash.add_argument('id', metavar='ID')
    trash.add_argument('--yes', metavar='ID', help='Remove without asking; give the full id to confirm')


def size_text(size):
    for unit in ('B', 'KB', 'MB', 'GB'):
        if size < 1024 or unit == 'GB':
            return f'{size:.0f} {unit}' if unit == 'B' else f'{size:.1f} {unit}'
        size /= 1024
    return str(size)


def listing(found):
    if not found:
        return 'No archives.'
    rows = [('KIND', 'ID', 'NAME', 'FROM', 'ARCHIVED', 'BY', 'SIZE', 'STATE')]
    for item in found:
        origin = item.project if item.kind == 'instance' else item.original
        rows.append((item.kind, item.id or '-', item.name, origin or '-', item.archived_at or '-', item.by or '-',
                     size_text(item.size), item.state))
    widths = [max(len(str(row[index])) for row in rows) for index in range(len(rows[0]))]
    lines = ['  '.join(str(value).ljust(width) for value, width in zip(row, widths)).rstrip() for row in rows]
    for item in found:
        if item.warning:
            lines.append(f'{item.path.name}: {item.warning}')
    return '\n'.join(lines)


def run_archives(args, context):
    from .. import archives
    verb, target = args.verb, getattr(args, 'id', None)
    for option, name in ((args.restore, 'restore'), (args.trash, 'trash')):
        if option:
            if verb or target:
                raise ValueError('Give evlet archives restore ID, trash ID, or one --restore/--trash option')
            verb, target = name, option
    if verb == 'restore':
        archives.unarchive(target, to=args.to, out=print)
        return
    if verb == 'trash':
        found = archives.find(target)
        if args.yes is None:
            if not sys.stdin.isatty():
                raise ValueError(f'Not removed. Run again with --yes {found.id} to remove it for good')
            print(f'This removes {found.kind} {found.name} ({found.id}) in {found.path} for good. It cannot be undone.')
            answer = input(f'Type the id {found.id} to remove it: ').strip()
        else:
            answer = args.yes
        archives.trash(found.id, confirm=answer, out=print)
        return
    if args.to or args.yes:
        raise ValueError('--to goes with restore and --yes with trash')
    found = archives.scan()
    if args.json:
        import json
        print(json.dumps([item.to_dict() for item in found], indent=2))
    else:
        print(f'Archive root: {archives.root()}')
        print(listing(found))


COMMANDS = {'archives': (add_archives, run_archives)}
