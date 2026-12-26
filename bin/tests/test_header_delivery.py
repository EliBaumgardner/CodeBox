import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class GuideDelivery(unittest.TestCase):
    def test_project_guide_is_scoped_and_updated(self):
        script = Path(__file__).resolve().parents[1] / "session-rules.sh"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = root / ".claude"
            config.mkdir()
            (config / "refactor.toml").write_text('[gates]\nrules_delivery = "turn"\n')
            guide = root / "Documentation" / "HeaderOverviews.md"
            guide.parent.mkdir()
            env = dict(os.environ, CODEBOX_PROJECT_DIR=folder, TMPDIR=folder)

            def deliver(*args):
                return subprocess.check_output(
                    ["bash", script, *args], cwd=root, env=env, text=True
                )

            baseline = deliver()
            self.assertIn("Key Design Rules", baseline)
            guide.write_text("Guide fixture for C++ headers")
            self.assertEqual(deliver().count(guide.read_text()), 1)
            for key in ["writer", "delegate"]:
                deliver("--turn", key)
                marker = root / ("codebox-rules-" + key)
                self.assertIn(guide.read_text(), marker.read_text())
                self.assertEqual(deliver("--turn", key), "")
                os.utime(marker, (1, 1))
                guide.write_text("Updated instructions for " + key)
                deliver("--turn", key)
                self.assertIn(guide.read_text(), marker.read_text())


if __name__ == "__main__":
    unittest.main()
