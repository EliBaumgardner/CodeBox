from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch, Mock

from refactor.editing import batch_edit
from refactor.editing.move import Layout, apply, plan, validate
from refactor.workspace import DEFAULT_WORKSPACE


class MoveTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.a = self.root / "Source/A"
        self.a.mkdir(parents=True)
        (self.root / 'Tests').mkdir()
        (self.a / 'X.h').write_text('#include "Y.h"\n')
        (self.a / 'Y.h').write_text('#pragma once\n')
        (self.root / 'Tests/T.cpp').write_text('#include "A/X.h"\n')
        (self.root / 'CMakeLists.txt').write_text('  Source/A/X.mm\n)\nset(APP\n  Source/A/Z.cpp\n)\n')
        subprocess.run(['git', 'init', '-q'], cwd=self.root, check=True)
        subprocess.run(['git', 'add', '.'], cwd=self.root, check=True)
        (self.a / 'X.h').write_text('#pragma once\n#include "Y.h"\n')
        (self.a / 'X.mm').write_text('#include "X.h"\n')
        self.manifest = dict(moves={'Source/A/X.h': 'Source/B/X.h', 'Source/A/X.mm': 'Source/B/X.mm'},
                             before={'Source/A/X.mm': 'Source/A/Z.cpp'})

    def build(self, args, **options):
        self.assertEqual(args, ['refactor.edit', '-', '--build'])
        with patch.object(batch_edit, 'ROOT', str(self.root)), patch.object(batch_edit, 'read', lambda name: (self.root / name).read_text()):
            for name, text in batch_edit.apply_replacements(batch_edit.parse_batch(options['input'])).items():
                (self.root / name).write_text(text)

    def test_round_trip(self):
        index = (self.root / '.git/index').read_bytes()
        changes = plan(self.root, self.manifest)
        validate(self.root, changes)
        self.assertFalse((self.root / 'Source/B').exists())
        apply(self.root, changes, self.build)
        self.assertIn('"A/Y.h"', (self.root / 'Source/B/X.h').read_text())
        self.assertIn('"B/X.h"', (self.root / 'Tests/T.cpp').read_text())
        self.assertIn('set(APP\n  Source/B/X.mm', (self.root / 'CMakeLists.txt').read_text())
        apply(self.root, [[b, a, new, old] for a, b, old, new in changes], self.build)
        validate(self.root, changes)
        self.assertEqual(index, (self.root / '.git/index').read_bytes())

    def test_move_between_include_roots(self):
        layout = Layout(bases=('Source', 'Modules', 'Tests'), roots=('Source', 'Modules/Lib/include', 'Modules/Lib/src'))
        manifest = dict(moves={'Source/A/X.h': 'Modules/Lib/include/A/X.h', 'Source/A/Y.h': 'Modules/Lib/src/A/Y.h'})
        apply(self.root, plan(self.root, manifest, layout), self.build, layout)
        self.assertIn('"A/Y.h"', (self.root / 'Modules/Lib/include/A/X.h').read_text())
        self.assertIn('"A/X.h"', (self.root / 'Tests/T.cpp').read_text())
        with self.assertRaises(ValueError):
            plan(self.root, dict(moves={'Modules/Lib/src/A/Y.h': 'Other/A/Y.h'}), layout)

    def test_module_unit_and_source_dir_entry(self):
        (self.a / 'M.cppm').write_text('export module P:M;\n')
        (self.root / 'CMakeLists.txt').write_text('  Source/A/M.cppm\n$<$<BOOL:ON>:${CMAKE_CURRENT_SOURCE_DIR}/Source/A/Z.cpp>\n')
        (self.a / 'Z.cpp').write_text('module P;\n')
        apply(self.root, plan(self.root, dict(moves={'Source/A/M.cppm': 'Source/B/M.cppm', 'Source/A/Z.cpp': 'Source/B/Z.cpp'})), self.build)
        cmake = (self.root / 'CMakeLists.txt').read_text()
        self.assertIn('  Source/B/M.cppm\n', cmake)
        self.assertIn('${CMAKE_CURRENT_SOURCE_DIR}/Source/B/Z.cpp>', cmake)

    def test_a_file_the_build_finds_by_folder_moves_with_a_build_alone(self):
        (self.a / 'M.cppm').write_text('export module P:M;\n')
        built = Mock()
        with patch.object(type(DEFAULT_WORKSPACE), 'build_targets', lambda workspace, paths: ['App']):
            apply(self.root, plan(self.root, dict(moves={'Source/A/M.cppm': 'Source/B/M.cppm'})), built)
        self.assertTrue((self.root / 'Source/B/M.cppm').is_file())
        self.assertFalse((self.a / 'M.cppm').exists())
        self.assertEqual(built.call_args.args[0][-2:], ['--target', 'App'])

    def test_failed_build(self):
        changes = plan(self.root, self.manifest)
        with self.assertRaises(RuntimeError):
            apply(self.root, changes, Mock(side_effect=RuntimeError()))
        validate(self.root, changes)

    def test_preflight(self):
        for target in ('../X.h', 'Source/A/Y.h', 'ArsNovaUI/X.h'):
            with self.assertRaises(ValueError):
                plan(self.root, dict(moves={'Source/A/X.h': target}))
        changes = plan(self.root, self.manifest)
        (self.a / 'X.h').write_text('changed')
        with self.assertRaises(ValueError):
            apply(self.root, changes, self.build)
        (self.root / 'Source/Y.h').write_text('another')
        (self.a / 'X.h').write_text('#include "Y.h"\n')
        with self.assertRaises(ValueError):
            plan(self.root, self.manifest)
