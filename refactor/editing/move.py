"""Plan simultaneous project moves and verify the rewritten tree with refactor.edit."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass

from refactor.workspace import BUILD_DIR, DEFAULT_WORKSPACE, ROOT, cxx_suffixes


suffixes = set(cxx_suffixes()) | {".c", ".m"}
directive = re.compile(r'^[ \t]*#[ \t]*include[ \t]*([<"])([^>"\n]+)[>"]', re.M)
literals = re.compile(r'//[^\n]*|/\*[\s\S]*?\*/|R"([^\s()]*)\([\s\S]*?\)\1"|"(?:[^"\\\n]|\\.)*"')


@dataclass(frozen=True)
class Layout:
    """Where project files may live (bases) and the folders a project include is spelled from
    (roots), such as an include root per library; Tests is also a root for the tests' own files."""

    bases: tuple = ('Source', 'Tests')
    roots: tuple = ('Source',)

    def searched(self, path):
        folders = [Path(folder) for folder in self.roots]
        if path.parts[0] == 'Tests':
            folders.append(Path('Tests'))
        return folders

    def spelling(self, path):
        folders = sorted([Path(folder) for folder in self.roots] + [Path('Tests')], key=lambda folder: len(folder.parts), reverse=True)
        for folder in folders:
            if path.is_relative_to(folder):
                return path.relative_to(folder).as_posix()
        raise ValueError(f'{path} is under no include root')


def projectFile(root, name, layout=Layout()):
    path = Path(name)
    if path.is_absolute() or '..' in path.parts or not path.parts or path.parts[0] not in layout.bases or path.suffix not in suffixes:
        raise ValueError(f'unsupported project path {name}')
    candidate = root / path
    if candidate.resolve() != candidate or any((parent / '.git').exists() for parent in candidate.parents if parent.is_relative_to(root) and parent != root):
        raise ValueError(f'cross-repository or linked path {name}')
    return path


def resolve(path, name, quoted, files, layout=Layout()):
    roots = layout.searched(path)
    if quoted:
        roots.insert(0, path.parent)
    matches = {Path(os.path.normpath(base / name)) for base in roots} & files
    if len(matches) > 1:
        raise ValueError(f'{path}: ambiguous include {name}')
    return next(iter(matches), None)


def includes(path, text, moves, inventory, layout=Layout()):
    files, future = inventory
    result = moves.get(path, path)
    masked = literals.sub(lambda match: re.sub(r'[^\n]', ' ', match.group()) if match.group().startswith(('/', 'R"')) else match.group(), text)
    replacements = []
    for match in directive.finditer(masked):
        quoted = match[1] == '"'
        target = resolve(path, match[2], quoted, files, layout)
        if target is None:
            if resolve(result, match[2], quoted, future, layout) or any(p.name == Path(match[2]).name for p in moves):
                raise ValueError(f'{path}: unresolved or shadowed include {match[2]}')
            continue
        destination = moves.get(target, target)
        name = match[2]
        if target in moves or path in moves:
            name = layout.spelling(destination)
            if quoted and destination.parent == result.parent:
                name = destination.name
        if resolve(result, name, quoted, future, layout) != destination:
            raise ValueError(f'{result}: would change include {name}')
        if name != match[2]:
            replacements.append((*match.span(2), name))
    for start, end, name in reversed(replacements):
        text = text[:start] + name + text[end:]
    return text


def cmake(text, moves, transfers):
    for path, destination in moves.items():
        pattern = r'(?:(?<=\}/)|(?<![\w./-]))' + re.escape(str(path)) + r'(?![\w./-])'
        if str(path) in transfers:
            anchor = transfers[str(path)]
            item = re.compile(r'^([ \t]*)' + re.escape(str(path)) + r'[ \t]*\n', re.M)
            before = re.compile(r'^([ \t]*)' + re.escape(anchor) + r'[ \t]*$', re.M)
            if len(item.findall(text)) != 1 or len(before.findall(text)) != 1 or len(re.findall(pattern, text)) != 1:
                raise ValueError(f'need unique CMake lines for {path} and {anchor}')
            text = item.sub('', text)
            text = before.sub(lambda match: match[1] + str(destination) + '\n' + match.group(), text)
        else:
            text = re.sub(pattern, str(destination), text)
    return text


def plan(root, manifest, layout=Layout()):
    moves = {}
    for old, new in manifest['moves'].items():
        path = projectFile(root, old, layout)
        destination = projectFile(root, new, layout)
        if not (root / path).is_file() or (root / destination).exists() or destination in moves.values() or path in moves:
            raise ValueError(f'missing source or collision {path} to {destination}')
        moves[path] = destination
    transfers = manifest.get('before', {})
    if not moves or set(transfers) - set(map(str, moves)) or set(manifest) - {'moves', 'before'}:
        raise ValueError('invalid move manifest or CMake transfer')
    files = {p.relative_to(root) for base in layout.bases for p in (root / base).rglob('*') if p.suffix in suffixes and p.is_file()}
    future = files.difference(moves).union(moves.values())
    if len({str(p).casefold() for p in future}) != len(files):
        raise ValueError('case-insensitive collision')
    changes = []
    for path in sorted(files | {Path('CMakeLists.txt')}):
        old = (root / path).read_bytes().decode()
        if path == Path('CMakeLists.txt'):
            new = cmake(old, moves, transfers)
        else:
            new = includes(path, old, moves, (files, future), layout)
        if path in moves or old != new:
            if path in files:
                projectFile(root, str(path), layout)
            changes.append([str(path), str(moves.get(path, path)), old, new])
    return changes


def validate(root, changes, layout=Layout()):
    for source, target, old, new in changes:
        for name in (source, target):
            if name != 'CMakeLists.txt':
                projectFile(root, name, layout)
            elif (root / name).is_symlink():
                raise ValueError('linked CMakeLists.txt')
        if (root / source).read_bytes() != old.encode() or (source != target and (root / target).exists()):
            raise ValueError(f'changed since planning {source} or {target}')


def apply(root, changes, build, layout=Layout()):
    validate(root, changes, layout)
    staged = []
    batch = []
    try:
        for source, target, old, new in changes:
            if source != target:
                (root / target).parent.mkdir(parents=True, exist_ok=True)
                os.link(root / source, root / target)
                (root / source).unlink()
            staged.append((source, target, old, new))
            if old != new:
                batch.extend([f'@@@ {target}', '<<<', old, '===', new, '>>>'])
        if batch:
            args = ['refactor.edit', '-', '--build']
            build(args, cwd=root, input='\n'.join(batch) + '\n', text=True, check=True)
        else:
            targets = DEFAULT_WORKSPACE.build_targets([target for _, target, _, _ in changes])
            if not targets:
                raise ValueError('no include or CMake change, and no build target, to verify the move with')
            build(['cmake', '--build', BUILD_DIR, '--target', *targets], cwd=root, check=True)
    except BaseException:
        for source, target, old, new in reversed(staged):
            if (root / target).read_bytes() == new.encode() and old != new:
                (root / target).write_bytes(old.encode())
            if source != target and not (root / source).exists():
                (root / target).rename(root / source)
        raise


def unique(pairs):
    result = dict(pairs)
    if len(pairs) != len(result):
        raise ValueError('duplicate manifest key')
    return result


def retire(root, opts):
    if opts.manifest or opts.rollback or not opts.paths:
        raise ValueError('retire takes only a list of clean tracked files')
    files = {projectFile(root, name) for name in opts.paths}
    for path in files:
        tracked = subprocess.check_output(['git', 'show', f'HEAD:{path}'], cwd=root)
        if tracked != (root / path).read_bytes() or str(path) in (root / 'CMakeLists.txt').read_text():
            raise ValueError(f'{path}: modified or still in CMake')
        subprocess.run(['git', 'diff', '--cached', '--quiet', '--', str(path)], cwd=root, check=True)
        print('retire', path)
    if opts.dry_run:
        return 0
    archive = Path(tempfile.mkdtemp(prefix='retired-'))
    stored = []
    try:
        for path in files:
            (archive / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).rename(archive / path)
            stored.append(path)
    except BaseException:
        for path in stored:
            (archive / path).rename(root / path)
        raise
    print('Archived originals in', archive)
    return 0


def run(opts):
    root = Path(ROOT).resolve()
    layout = Layout(bases=DEFAULT_WORKSPACE.edit_roots, roots=DEFAULT_WORKSPACE.include_roots)
    try:
        if opts.retire:
            return retire(root, opts)
        if opts.rollback and not opts.manifest and not opts.paths:
            saved = json.loads(Path(opts.rollback).read_text())
            if saved['root'] != str(root):
                raise ValueError('journal belongs to another project')
            changes = [[b, a, new, old] for a, b, old, new in saved['changes']]
        elif opts.manifest and not opts.paths and not opts.rollback:
            changes = plan(root, json.loads(Path(opts.manifest).read_text(), object_pairs_hook=unique), layout)
        elif len(opts.paths) == 2 and not opts.manifest and not opts.rollback:
            changes = plan(root, {'moves': {opts.paths[0]: opts.paths[1]}}, layout)
        else:
            raise ValueError('supply source and destination, --manifest or --rollback')
        validate(root, changes, layout)
        for source, target, old, new in changes:
            print(source, 'to', target, flush=True)
        if not opts.dry_run:
            with tempfile.NamedTemporaryFile('w', prefix='moves-', suffix='.json', delete=False) as journal:
                json.dump(dict(root=str(root), changes=changes), journal)
            apply(root, changes, subprocess.run, layout)
            print('Rollback with refactor.move --rollback', journal.name)
        return 0
    except (ValueError, TypeError, AttributeError, KeyError, OSError, subprocess.CalledProcessError) as error:
        print(f'refactor.move: {error}', file=sys.stderr)
        return 2
