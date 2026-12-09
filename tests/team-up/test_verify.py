from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest


CHECKS = Path(__file__).resolve().parents[2] / "scripts" / "checks.py"


class VerifyWarningsTest(unittest.TestCase):
    def test_shard_forwards_warning_after_passing_test_without_progress_dot(self):
        checks = runpy.run_path(str(CHECKS))
        with TemporaryDirectory() as directory:
            (Path(directory) / "test_warnings.py").write_text("""
import unittest
import warnings

class WarningsTest(unittest.TestCase):
    def test_a_passes(self):
        pass

    def test_b_warns(self):
        with warnings.catch_warnings():
            warnings.simplefilter("always")
            warnings.warn_explicit("fixture warning", UserWarning, "warning_source.py", 5)
""")
            _, result = checks["run_test_shard"](directory, 1, 0)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(checks["extra_stderr"](result.stderr),
                         "warning_source.py:5: UserWarning: fixture warning\n")
