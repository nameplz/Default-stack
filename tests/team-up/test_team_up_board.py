from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from test_team_up import TeamUpTest


SCRIPTS = Path(__file__).resolve().parents[2] / "plugin/skills/team-up/scripts"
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


class ClosedFailureBoardTest(TeamUpTest):
    def write_host_exit(self, dispatch, turn, terminal, code):
        identity = {"pid": 4242, "started": "fixture-start"}
        path = self.db.with_name(f".{self.db.name}.turns") / f"d{dispatch}-t{turn}"
        path.mkdir(parents=True, mode=0o700)
        (path / "runtime.json").write_text(json.dumps(identity), encoding="utf-8")
        (path / "exit.json").write_text(json.dumps({
            "created": True, "code": code, "streams_eof": True, "identity": identity,
            "session": "00000000-0000-4000-8000-000000000001", "terminal": terminal,
            "observed_at": "2026-12-01T00:00:00+00:00",
        }), encoding="utf-8")
        (path / "host.json").write_text(json.dumps({
            "worker": "agy", "context_tag": "fixture", "placement_tag": ["0:0"],
        }), encoding="utf-8")

    def test_print_timeout_needs_user_and_worker_error_stays_failure(self):
        worktree = self.linked_worktree()
        run = self.run_create(1)
        cases = (
            ("print-timeout", 3, "출력 시간 초과 · 확인 필요", "print-timeout"),
            ("worker-error", 0, "실패", None),
        )
        for terminal, code, _, _ in cases:
            task = self.task(run, f"Close {terminal}", worker="agy")
            dispatch = self.invoke(
                "reserve", run, "--task", task, "--worktree", worktree, "--branch", "assigned",
            )["id"]
            turn = self.begin(dispatch)
            self.write_host_exit(dispatch, turn, terminal, code)
            closed = self.invoke("exited", dispatch, "--turn", turn, "--code", code, "--host-evidence")
            self.assertEqual((closed["phase"], closed["outcome"]), ("closed", "failure"))
        board = self.invoke("board", run, "--json")
        needs = next(group for group in board["groups"] if group["key"] == "needs_user")
        self.assertEqual(
            [(item["fact"], item.get("action_reason")) for item in needs["tasks"]],
            [(fact, reason) for _, _, fact, reason in cases],
        )
        page = self.db.parent / "board.html"
        self.invoke("board", run, "--html", page)
        html = page.read_text(encoding="utf-8")
        self.assertIn('<section class="needs_user">', html)
        for _, _, fact, _ in cases:
            self.assertIn(f'<p class="fact">{fact}</p>', html)


class ModelEffortBoardTest(TeamUpTest):
    def test_board_renders_model_and_effort_in_text_json_and_html(self):
        run = self.run_create()
        plain_task = self.task(run, "Default worker", worker="codex")
        model_task = self.task(run, "Model only", "--model", "claude-sonnet-4-6", worker="claude")
        effort_task = self.task(run, "Effort only", "--effort", "high", worker="cursor")
        both_task = self.task(run, "Both set", "--model", "gemini-4-carbon-low", "--effort", "low", worker="agy")
        escaped_task = self.task(run, "Escaped meta", "--model", "<m&1>", "--effort", 'hi"x"', worker="agy")

        payload = self.invoke("board", run, "--json")
        cards = {item["task_id"]: item for group in payload["groups"] for item in group["tasks"]}
        self.assertNotIn("model", cards[plain_task])
        self.assertNotIn("effort", cards[plain_task])
        self.assertEqual(cards[model_task]["model"], "claude-sonnet-4-6")
        self.assertNotIn("effort", cards[model_task])
        self.assertNotIn("model", cards[effort_task])
        self.assertEqual(cards[effort_task]["effort"], "high")
        self.assertEqual((cards[both_task]["model"], cards[both_task]["effort"]), ("gemini-4-carbon-low", "low"))
        self.assertEqual((cards[escaped_task]["model"], cards[escaped_task]["effort"]), ("<m&1>", 'hi"x"'))

        text = subprocess.run([*self.command, "board", str(run)], cwd=self.cwd,
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertIn(f"  #{plain_task} codex Default worker  대기열", text.stdout)
        self.assertIn(f"  #{model_task} claude (claude-sonnet-4-6) Model only  대기열", text.stdout)
        self.assertIn(f"  #{effort_task} cursor (high) Effort only  대기열", text.stdout)
        self.assertIn(f"  #{both_task} agy (gemini-4-carbon-low · low) Both set  대기열", text.stdout)

        page = self.db.parent / "model-effort.html"
        self.invoke("board", run, "--html", page)
        html = page.read_text(encoding="utf-8")
        self.assertIn(f'<div class="task-meta"><strong>#{plain_task}</strong> codex</div>', html)
        self.assertIn(f'<div class="task-meta"><strong>#{model_task}</strong> claude (claude-sonnet-4-6)</div>', html)
        self.assertIn(f'<div class="task-meta"><strong>#{effort_task}</strong> cursor (high)</div>', html)
        self.assertIn(
            f'<div class="task-meta"><strong>#{both_task}</strong> agy (gemini-4-carbon-low · low)</div>',
            html,
        )
        self.assertIn(
            f'<div class="task-meta"><strong>#{escaped_task}</strong> agy (&lt;m&amp;1&gt; · hi&quot;x&quot;)</div>',
            html,
        )


def load_tests(loader, standard_tests, pattern):
    suite = unittest.TestSuite()
    suite.addTests(loader.loadTestsFromTestCase(TeamUpBoardTest))
    suite.addTests(loader.loadTestsFromTestCase(StoppedQuestionBoardTest))
    suite.addTests(loader.loadTestsFromTestCase(ClosedFailureBoardTest))
    suite.addTests(loader.loadTestsFromTestCase(ModelEffortBoardTest))
    return suite
