from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from test_team_up import TeamUpTest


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


class StoppedQuestionBoardTest(TeamUpTest):
    def test_stopped_waiting_question_stays_on_the_user_turn_until_stopped_exit(self):
        run = self.run_create(1)
        task = self.task(run, "Ask then stop")
        dispatch, turn = self.start(run, task)
        question = self.invoke("record", dispatch, "--turn", turn, "Which file?")
        waiting = self.exit_worker(dispatch, turn, code=0)
        self.assertEqual(waiting["phase"], "waiting")
        self.invoke("stop", dispatch)
        refused = self.invoke("answer", question["id"], "Later", expected=1)
        self.assertIn("no longer accepts answers", refused.stderr)
        other = self.task(run, "Needs the slot")
        self.assertIsNone(self.invoke("reserve", run, "--task", other))
        board = self.invoke("board", run, "--json")
        needs = next(group for group in board["groups"] if group["key"] == "needs_user")
        self.assertEqual(needs["tasks"][0]["fact"], "중단 요청됨, 종료 확인 필요")
        self.assertEqual(needs["tasks"][0]["phase"], "waiting")
        self.assertEqual(needs["tasks"][0]["questions"][0]["text"], "Which file?")
        text = subprocess.run(
            [*self.command, "board", str(run)],
            cwd=self.cwd, env={**os.environ, "TEAM_UP_GH": str(self.fake_gh)},
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertIn("내 차례 (1)", text.stdout)
        self.assertIn("중단 요청됨, 종료 확인 필요", text.stdout)
        page = self.db.parent / "board.html"
        self.invoke("board", run, "--html", page)
        html = page.read_text(encoding="utf-8")
        self.assertIn(
            '<section class="needs_user">\n<h2>내 차례 <span class="count">1</span></h2>',
            html,
        )
        self.assertIn('<p class="fact">중단 요청됨, 종료 확인 필요</p>', html)
        closed = self.invoke("exited", dispatch, "--turn", turn, "--code", 0, "--stopped")
        self.assertEqual((closed["phase"], closed["outcome"]), ("closed", "stopped"))
        self.assertEqual(self.invoke("reserve", run, "--task", other)["task_id"], other)


def load_tests(loader, standard_tests, pattern):
    suite = unittest.TestSuite()
    suite.addTests(loader.loadTestsFromTestCase(TeamUpBoardTest))
    suite.addTests(loader.loadTestsFromTestCase(StoppedQuestionBoardTest))
    return suite
