from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from team_up_board import board_entry, board_finished


class TeamUpBoardTest(unittest.TestCase):
    def test_closed_outcome_groups_labels_and_finished_state(self):
        cases = (
            ("failure", "needs_user", "실패"),
            ("incomplete", "needs_user", "미완료"),
            ("stopped", "needs_user", "중지됨"),
            ("start-failed", "needs_user", "시작 실패"),
            ("abandoned", "done", "포기됨"),
            ("taken-over", "done", "인계됨"),
        )
        for outcome, expected_group, expected_fact in cases:
            with self.subTest(outcome=outcome):
                dispatch = {
                    "phase": "closed", "outcome": outcome, "abandon_reason": None, "taken_over": False,
                }
                dispatches = [dispatch, dispatch.copy()] if outcome == "start-failed" else [dispatch]
                group, fact, _ = board_entry({}, dispatches, [], [], [], {}, None, datetime.now(timezone.utc))
                with self.subTest(check="finished"):
                    result = {"groups": [{"key": group, "tasks": [{"fact": fact}]}]}
                    self.assertIs(board_finished(result), expected_group == "done")
                self.assertEqual((group, fact), (expected_group, expected_fact))

    def test_board_html_creates_missing_parent_directories(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            path = root / "output with spaces" / "nested" / "board.html"
            command = [sys.executable, str(SCRIPTS / "team_up.py"), "--db", str(root / "state.db")]
            cwd = SCRIPTS.parents[3]
            for args in (["init"], ["run-create", "--goal", "Render board", "--slots", "1"]):
                result = subprocess.run([*command, *args], cwd=cwd, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
            run = json.loads(result.stdout)["id"]
            self.assertFalse(path.parent.exists())
            result = subprocess.run(
                [*command, "board", str(run), "--html", str(path)],
                cwd=cwd, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), {"path": str(path), "finished": False})
            self.assertIn(f"<h1>Run #{run}</h1>", path.read_text(encoding="utf-8"))
