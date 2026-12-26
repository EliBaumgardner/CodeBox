import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from treeval import claims


class EffectReview(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.tree = self.root / 'treejev/trees/claim_effect.json'
        self.tree.parent.mkdir(parents=True)
        self.tree.touch()
        (self.root / 'A.cpp').write_text('start();\n')
        (self.root / 'B.h').write_text('finish();\n')
        self.lines = ['- A.cpp:1, B.h:1 - Work stops. quote: "start();" (verified)',
                      '- A.cpp:1 - Work begins. quote: "start();" (verified)']

    def test_send_both_sites_and_request_a_trace_only_on_flag(self):
        with mock.patch.object(claims, 'judged', return_value=({'1'}, ['2'])) as judge:
            questions = claims.effect_questions(self.lines, self.root)
        units, root, tree = judge.call_args.args
        self.assertEqual((root, tree), (self.root, 'claim_effect'))
        self.assertIn('start();', units[0]['source'])
        self.assertIn('finish();', units[0]['source'])
        self.assertEqual(len(questions), 1)
        self.assertIn('Work stops', questions[0])

    def test_no_external_sources_or_unconfigured_projects(self):
        with mock.patch.object(claims, 'judged') as judge:
            claims.effect_questions(['- /outside/file.cpp:1 - x'], self.root)
            self.tree.unlink()
            claims.effect_questions(self.lines, self.root)
            judge.assert_not_called()

    def test_rejected_units_are_unresolved(self):
        response = 'summary\n{"flagged":[],"passed":[{"id":"1"}],"rejected":[{"id":"2"}]}'
        with mock.patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, response)):
            self.assertEqual(claims.judged([{'id': '1'}, {'id': '2'}], self.root), (set(), ['2']))

    def test_unavailable_tree_does_not_refute_a_claim(self):
        with mock.patch.object(subprocess, 'run', side_effect=FileNotFoundError):
            self.assertEqual(claims.effect_questions(self.lines, self.root), [])
