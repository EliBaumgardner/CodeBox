import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


BIN = Path(__file__).resolve().parents[1]


class DelegateScope(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.brief = self.root / 'prompt.md'
        self.brief.write_text('# Edit list\n[view] Source/My File.cpp | View::paint | 3 | update\n'
                              '1. Source/Added.h | -\n## Read first\nSource/Other.cpp | context\n')
        for base in (self.root, self.root / 'before'):
            (base / 'Source').mkdir(parents=True)
            for name in ['My File.cpp', 'Other.cpp']:
                (base / 'Source' / name).write_text('local edit')
            (base / 'CMakeLists.txt').write_text('project')

    def gate(self):
        return subprocess.run([sys.executable, str(BIN / 'delegate_scope.py'), str(self.brief),
                               'Source', '--before', 'before'], cwd=self.root, text=True, capture_output=True)

    def guard(self, path):
        env = dict(os.environ, CODEBOX_DELEGATE='run', CODEBOX_EDIT_SCOPE=str(self.brief))
        return subprocess.check_output(['bash', str(BIN / 'delegate-guard.sh')], cwd=self.root, text=True,
                                       env=env, input=json.dumps({'tool_input': {'file_path': path}}))

    def test_correction_cannot_restore_a_preexisting_change(self):
        (self.root / 'Source/My File.cpp').write_text('first edit')
        (self.root / 'Source/Added.h').write_text('new')
        self.assertEqual(self.gate().returncode, 0)
        self.assertEqual(self.guard('Source/My File.cpp'), '')
        self.assertIn('deny', self.guard(str(self.root / 'Source/Other.cpp')))
        target = self.root / 'Source/Other.cpp'
        target.write_text('later edit')
        result = self.gate()
        self.assertEqual(result.returncode, 1)
        self.assertIn('Other.cpp', result.stdout)
        self.assertEqual(target.read_text(), 'later edit')

    def test_unlisted_addition_deletion_and_build_change(self):
        (self.root / 'Source/Other.cpp').unlink()
        (self.root / 'Source/Other.h').touch()
        (self.root / 'CMakeLists.txt').write_text('edited')
        result = self.gate()
        self.assertEqual(result.returncode, 1)
        for name in ('Other.h', 'Other.cpp', 'CMakeLists.txt'):
            self.assertIn(name, result.stdout)

    def test_legacy_briefs_keep_test_protection(self):
        self.brief.write_text('# Edit list\nEdit the view.\n```\nSource/A.cpp | x\n```\n')
        self.assertEqual(self.guard('Source/Other.cpp'), '')
        self.assertIn('deny', self.guard('Tests/Other.cpp'))
