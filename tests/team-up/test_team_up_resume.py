from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / "plugin/skills/team-up/scripts/team_up.py"
THREAD = "00000000-0000-4000-8000-000000000001"


class ResumeTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "repo"
        self.tree = self.root / "worker"
        self.state = self.root / "state"
        self.state.mkdir(mode=0o700)
        self.db = self.state / "test.db"
        self.env = dict(os.environ, TEAM_UP_DB=str(self.db), CODEX_HOME=str(self.root / "codex-home"),
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.env.pop("CODEX_SANDBOX", None)
        self.git("init", "-q", "-b", "main", self.repo, cwd=self.root)
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "-qm", "Fixture", "--allow-empty")
        self.git("worktree", "add", "-qb", "worker", self.tree)
        self.head = self.git("rev-parse", "HEAD").strip()
        self.tooldir = self.root / "bin"
        self.tooldir.mkdir()
        codex = self.tooldir / "codex"
        codex.write_text(f"#!{sys.executable}\n" + FAKE_CODEX)
        codex.chmod(0o700)
        ps = self.tooldir / "ps"
        ps.write_text("#!/bin/sh\nprintf 'fixture-process-%s\\n' \"$2\"\n")
        ps.chmod(0o700)
        self.env.update(PATH=f"{self.tooldir}{os.pathsep}{self.env['PATH']}", FIXTURE_ROOT=str(self.root),
                        FIXTURE_THREAD=THREAD)
        self.cli("init")
        self.run_id = self.cli("run-create", "--goal", "검증 Run", "--slots", 1)["id"]
        self.task = self.create_task()
        self.dispatch = self.cli("reserve", self.run_id, "--task", self.task,
                                 "--worktree", self.tree, "--branch", "worker")["id"]
        self.cli("begin", self.dispatch)
        self.brief = self.state / "first.txt"
        self.brief.write_text("첫 턴 합성 입력\n")
        if evidence := os.environ.get("VERIFY_TEAM_UP_RESUME_EVIDENCE"):
            self.addCleanup(self.capture, Path(evidence))

    def git(self, *args, cwd=None):
        return subprocess.check_output(["git", *map(str, args)], cwd=cwd or self.repo,
                                       env=self.env, text=True)

    def command(self, *args):
        return [sys.executable, str(SCRIPT), "--db", str(self.db), *map(str, args)]

    def cli(self, *args, code=0, env=None):
        result = subprocess.run(self.command(*args), cwd=self.repo, text=True, capture_output=True,
                                env=env or self.env, timeout=15)
        self.assertEqual(result.returncode, code, result.stderr or result.stdout)
        return result.stderr if code else json.loads(result.stdout)

    def create_task(self):
        return self.cli("task-create", self.run_id, "--worker", "codex", "--goal", "합성 목표",
                        "--scope", "read-only", "--evidence", "합성 근거")["id"]

    def host(self, turn, *options, code=0, env=None):
        return self.cli("codex-turn", self.dispatch, "--turn", turn, "--host-approved", *options,
                        code=code, env=env)

    def reconcile(self, turn, token=None):
        options = () if token is None else ("--token", token)
        return self.cli("codex-reconcile", self.dispatch, "--turn", turn, *options)

    def finish_first(self):
        self.host(1, "--brief-file", self.brief, "--verify-command", "git status --short")
        finished = self.reconcile(1)
        self.assertEqual((finished["session"], finished["outcome"]), (THREAD, "incomplete"))

    def reserve_resume(self, code=0):
        return self.cli("resume-same", self.dispatch, "--turn", 1, "--confirmed-head", self.head,
                        "--side-effects-checked", code=code)

    def claim(self, owner="coordinator", *flags, code=0):
        return self.cli("resume-same", self.dispatch, "--turn", 1, "--claim", owner,
                        "--host-approved", *flags, code=code)

    def calls(self):
        path = self.root / "calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def capture(self, evidence):
        status = self.cli("status", self.run_id)
        data = {"calls": self.calls(), "exit_reports": status["codex_exits"],
                "dispatches": [{key: dispatch[key] for key in ("id", "turn", "phase", "outcome", "exit_code",
                                                              "stop_requested", "taken_over")}
                               for dispatch in status["dispatches"]],
                "attempts": [{key: attempt[key] for key in ("state", "action_reason", "from_turn", "next_turn",
                                                           "runtime_identity")}
                             for attempt in status["resume_attempts"]]}
        (evidence / f"{self._testMethodName}.json").write_text(json.dumps(data, indent=2) + "\n")

    def test_same_session_turn_and_unconsumed_instruction(self):
        self.cli("note", self.run_id, "합성 노트")
        self.cli("instruct", self.dispatch, "합성 지시")
        self.finish_first()
        self.assertEqual(self.reserve_resume()["phase"], "resume-pending")
        board = self.cli("board", self.run_id, "--json")["groups"][0]["tasks"][0]
        self.assertEqual(board["phase"], "resume-pending")
        self.assertIsInstance(board["resume_after"], int)
        html = self.root / "board.html"
        self.cli("board", self.run_id, "--html", html)
        self.assertIn("재개 호스트 승인 필요 · <time datetime=", html.read_text())
        token = self.claim()["token"]
        self.host(2, "--token", token)
        self.assertEqual(self.reconcile(2, token)["session"], THREAD)
        self.assertIn("stale turn", self.cli("exited", self.dispatch, "--turn", 1, "--code", 0, code=1))
        self.assertEqual(self.reconcile(2, token)["outcome"], "incomplete")
        state = self.cli("status", self.run_id)
        self.assertEqual(state["messages"][0]["consumed"], 0)
        attempt = state["resume_attempts"][0]
        self.assertEqual((attempt["state"], attempt["next_turn"]), ("exited", 2))
        first, second = self.calls()
        self.assertNotEqual(first["pid"], second["pid"])
        self.assertTrue(second["same_session"] and second["brief_matches"])
        self.assertEqual(second["pid"], attempt["runtime_identity"]["pid"])
        journal = self.state / ".test.db.turns" / "d1-t2"
        self.assertEqual(json.loads((journal / "brief.json").read_text())["message_ids"],
                         [state["messages"][0]["id"]])
        self.assertEqual(journal.stat().st_mode & 0o077, 0)

    def test_claim_is_exclusive_and_pre_approval_pickup_fences_old_token(self):
        self.finish_first()
        self.reserve_resume()
        with ThreadPoolExecutor(max_workers=2) as pool:
            calls = [pool.submit(subprocess.run, self.command("resume-same", self.dispatch, "--turn", 1,
                                             "--claim", name, "--host-approved"), cwd=self.repo, env=self.env,
                                 capture_output=True, text=True, timeout=10)
                     for name in ("first", "second")]
        results = [call.result() for call in calls]
        self.assertEqual(sorted(result.returncode for result in results), [0, 1])
        old = json.loads(next(result.stdout for result in results if result.returncode == 0))["token"]
        current = self.claim("new", "--replace-token", old)["token"]
        self.assertNotEqual(old, current)
        self.host(2, "--token", old, code=1)
        self.cli("takeover", self.dispatch)
        self.host(2, "--token", current, code=1)
        self.assertEqual(len(self.calls()), 1)

    def test_no_approval_or_stale_worktree_or_session_can_start(self):
        self.finish_first()
        self.reserve_resume()
        self.cli("resume-same", self.dispatch, "--turn", 1, "--claim", "fixture", code=1)
        token = self.claim()["token"]
        self.cli("codex-turn", self.dispatch, "--turn", 2, "--token", token, code=1)
        self.host(2, "--token", token, code=1, env={**self.env, "CODEX_SANDBOX": "seatbelt"})
        release = self.cli("resume-same", self.dispatch, "--turn", 1, "--release-token", token)
        self.assertEqual(release["phase"], "resume-pending")
        self.host(2, "--token", token, code=1)
        token = self.claim()["token"]
        self.git("switch", "-qc", "moved", cwd=self.tree)
        self.host(2, "--token", token, code=1)
        self.assertEqual(self.cli("status", self.run_id)["resume_attempts"][0]["state"], "failed")
        self.assertEqual(len(self.calls()), 1)

    def test_stale_session_is_closed_before_authorization(self):
        self.finish_first()
        self.reserve_resume()
        token = self.claim()["token"]
        for rollout in (Path(self.env["CODEX_HOME"]) / "sessions").glob("*.jsonl"):
            rollout.unlink()
        self.host(2, "--token", token, code=1)
        self.assertEqual(self.cli("status", self.run_id)["resume_attempts"][0]["state"], "failed")
        self.assertEqual(len(self.calls()), 1)

    def test_answer_before_nonzero_exit_and_conflicting_reports(self):
        question = self.cli("record", self.dispatch, "--turn", 1, "합성 질문")
        self.cli("answer", question["id"], "합성 답변")
        self.host(1, "--brief-file", self.brief, env={**self.env, "FIXTURE_EXIT": "1"})
        first = self.reconcile(1)
        self.assertEqual((first["phase"], first["exit_code"]), ("waiting", 1))
        self.assertEqual(self.reconcile(1)["phase"], "waiting")
        self.cli("exited", self.dispatch, "--turn", 1, "--code", 0, "--host-evidence", code=1)
        self.reserve_resume(code=1)
        self.assertEqual(self.cli("begin", self.dispatch)["messages"][0]["answer"], "합성 답변")

    def test_pending_frees_slot_while_holding_task_and_worktree(self):
        self.finish_first()
        self.reserve_resume()
        other = self.create_task()
        self.cli("reserve", self.run_id, "--task", other, "--worktree", self.tree, "--branch", "worker", code=1)
        self.cli("retry", self.dispatch, code=1)
        blocker = self.cli("reserve", self.run_id, "--task", other)["id"]
        self.claim(code=1)
        read_at = time.monotonic()
        waiting = self.cli("wait", self.run_id, "--timeout", ".2")
        self.assertGreaterEqual(time.monotonic() - read_at, .2)
        self.assertEqual(waiting["events"], [])
        self.cli("ack", self.run_id, waiting["cursor"])
        self.assertEqual(self.cli("wait", self.run_id, "--timeout", 0)["resume_attempts"][0]["state"], "pending")
        self.cli("stop", blocker)
        self.claim()
        self.assertEqual(self.cli("stop", self.dispatch)["phase"], "closed")
        self.assertEqual(len(self.calls()), 1)

    def crash_launcher(self, token, checkpoint):
        harness = """
import os, runpy, sys
main = runpy.run_path(sys.argv.pop(1))["main"]
checkpoint = sys.argv.pop(1)
if checkpoint == "authorized":
    main.__globals__["run_worker"] = lambda *args: os._exit(90)
else:
    import subprocess
    spawn = subprocess.Popen
    def exit_at_spawn(argv, *args, **kwargs):
        if argv[1] == "exec":
            os._exit(90)
        return spawn(argv, *args, **kwargs)
    subprocess.Popen = exit_at_spawn
sys.exit(main())
"""
        command = [sys.executable, "-c", harness, str(SCRIPT), checkpoint, "--db", str(self.db),
                   "codex-turn", str(self.dispatch), "--turn", "2", "--token", token, "--host-approved"]
        result = subprocess.run(command, cwd=self.repo, env=self.env, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 90, result.stderr)

    def test_after_authorization_confirmed_missing_worker_is_not_relaunched(self):
        self.finish_first()
        self.reserve_resume()
        token = self.claim()["token"]
        self.crash_launcher(token, "authorized")
        self.host(2, "--token", token, code=1)
        self.assertEqual(self.reconcile(2)["phase"], "closed")
        attempt = self.cli("status", self.run_id)["resume_attempts"][0]
        self.assertEqual((attempt["state"], attempt["action_reason"]), ("failed", "worker-not-created"))
        self.assertEqual(len(self.calls()), 1)

    def assert_uncreated_first_turn_releases_slot(self, outcome, action, *options):
        (self.tooldir / "codex").write_text(f"#!{self.root / 'missing-interpreter'}\n")
        host = self.host(1, "--brief-file", self.brief)
        observed = json.loads((Path(host["evidence_dir"]) / "exit.json").read_text())
        self.assertIs(observed["created"], False)
        self.cli(action, self.dispatch, *options)
        result = self.reconcile(1)
        self.assertEqual((result["phase"], result["outcome"], result["exit_code"], result["runtime"]),
                         ("closed", outcome, 127, None))
        task = self.create_task()
        self.assertEqual(self.cli("reserve", self.run_id, "--task", task)["task_id"], task)
        self.assertEqual(self.calls(), [])

    def test_uncreated_first_turn_honors_stop(self):
        self.assert_uncreated_first_turn_releases_slot("stopped", "stop")

    def test_uncreated_first_turn_honors_abandon(self):
        self.assert_uncreated_first_turn_releases_slot("abandoned", "abandon", "--reason", "실행 없이 폐기")

    def test_indeterminate_creation_keeps_claim_and_defers_takeover(self):
        self.finish_first()
        self.reserve_resume()
        token = self.claim()["token"]
        self.crash_launcher(token, "launching")
        self.host(2, "--token", token, code=1)
        self.cli("exited", self.dispatch, "--turn", 2, "--token", token, "--code", 0, code=1)
        self.assertFalse(self.cli("takeover", self.dispatch)["taken_over"])
        self.assertEqual(self.reconcile(2)["phase"], "running")
        self.assertFalse(self.cli("reserve", self.run_id, "--task", self.create_task()))
        self.cli("retry", self.dispatch, code=1)
        attempt = self.cli("status", self.run_id)["resume_attempts"][0]
        self.assertEqual((attempt["state"], attempt["action_reason"]), ("authorized", "runtime-unconfirmed"))
        self.assertEqual(len(self.calls()), 1)

    def test_pickup_registers_existing_pid_and_waits_for_stopped_runtime(self):
        self.finish_first()
        self.reserve_resume()
        token = self.claim()["token"]
        command = self.command("codex-turn", self.dispatch, "--turn", 2, "--token", token, "--host-approved")
        env = {**self.env, "FIXTURE_PAUSE": "1"}
        with subprocess.Popen(command, cwd=self.repo, env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as wrapper:
            ready = self.root / "ready"
            identity = self.state / ".test.db.turns" / "d1-t2" / "runtime.json"
            deadline = time.monotonic() + 5
            while not (ready.exists() and identity.exists()) and time.monotonic() < deadline and wrapper.poll() is None:
                time.sleep(.01)
            try:
                self.assertTrue(ready.is_file())
                self.assertIsNone(self.cli("status", self.run_id)["dispatches"][0]["runtime"])
                self.cli("started", self.dispatch, "--turn", 2, "--runtime", "incorrect", code=1)
                live = self.reconcile(2)
                self.assertIn(str(self.calls()[1]["pid"]), live["runtime"])
                self.assertEqual(self.cli("status", self.run_id)["resume_attempts"][0]["state"], "started")
                self.assertFalse(self.cli("takeover", self.dispatch)["taken_over"])
                _, stderr = wrapper.communicate(timeout=10)
                self.assertEqual(wrapper.returncode, 0, stderr)
            finally:
                if wrapper.poll() is None:
                    (self.root / "released").touch()
                    wrapper.communicate(timeout=10)
        completed = self.reconcile(2)
        self.assertEqual((completed["phase"], completed["outcome"], completed["taken_over"]),
                         ("closed", "taken-over", 1))
        self.assertLess(completed["exit_code"], 0)
        self.assertEqual(len(self.calls()), 2)

    def test_done_survives_nonzero_exit_and_cancellation(self):
        report = {"status": "success", "result": "합성 완료", "changed_code": False,
                  "verification": [{"command": "true", "exit_code": 0, "location": "일회용"}]}
        env = {**self.env, "FIXTURE_EXIT": "1", "FIXTURE_DONE": json.dumps(report), "FIXTURE_SCRIPT": str(SCRIPT)}
        self.host(1, "--brief-file", self.brief, env=env)
        self.cli("stop", self.dispatch)
        stopped = self.reconcile(1)
        self.assertEqual((stopped["outcome"], stopped["exit_code"], stopped["stop_requested"]), ("success", 1, 1))
        self.assertEqual(stopped["evidence"], report)

    def test_approval_block_prevents_reservation(self):
        self.host(1, "--brief-file", self.brief, env={**self.env, "FIXTURE_BLOCK": "1"})
        self.assertEqual(self.reconcile(1)["outcome"], "failure")
        self.assertEqual(self.cli("status", self.run_id)["codex_exits"][0]["terminal"], "approval-blocked")
        self.reserve_resume(code=1)
        self.assertEqual(len(self.calls()), 1)

    def test_truncated_envelope_prevents_reservation(self):
        self.host(1, "--brief-file", self.brief, env={**self.env, "FIXTURE_TRUNCATE": "1"})
        self.assertEqual(self.reconcile(1)["outcome"], "failure")
        self.assertEqual(self.cli("status", self.run_id)["codex_exits"][0]["terminal"], "invalid-output")
        self.reserve_resume(code=1)
        self.assertEqual(len(self.calls()), 1)

    def test_manual_resume_preserves_model_and_effort_and_refuses_change(self):
        task = self.cli("task-create", self.run_id, "--worker", "codex", "--goal", "모델 지정",
                        "--scope", "read-only", "--evidence", "합성 근거",
                        "--model", "gpt-5-codex", "--effort", "high")["id"]
        self.cli("stop", self.dispatch)
        self.cli("exited", self.dispatch, "--turn", 1, "--code", 0, "--stopped")
        self.dispatch = self.cli("reserve", self.run_id, "--task", task,
                                 "--worktree", self.tree, "--branch", "worker")["id"]
        self.cli("begin", self.dispatch)
        self.finish_first()
        self.assertEqual(self.reserve_resume()["phase"], "resume-pending")
        token = self.claim()["token"]
        self.host(2, "--token", token)
        self.reconcile(2, token)
        first, second = self.calls()
        for call in (first, second):
            self.assertIn("--model", call["args"])
            self.assertEqual(call["args"][call["args"].index("--model") + 1], "gpt-5-codex")
            self.assertIn('model_reasoning_effort="high"', call["args"])
        self.assertLess(second["args"].index("--model"), second["args"].index("resume"))
        self.assertLess(second["args"].index('model_reasoning_effort="high"'), second["args"].index("resume"))
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE tasks SET model = 'o4-mini' WHERE id = ?", (task,))
        error = self.cli("resume-same", self.dispatch, "--turn", 2, "--confirmed-head", self.head,
                         "--side-effects-checked", code=1)
        self.assertIn("changed", error)


FAKE_CODEX = '''
import json
import os
from pathlib import Path
import subprocess
import sys
import time

args = sys.argv[1:]
if args == ["--version"]:
    print("codex-cli fixture")
    sys.exit(0)
root = Path(os.environ["FIXTURE_ROOT"])
session = os.environ["FIXTURE_THREAD"]
resume = "resume" in args
prompt = sys.stdin.read()
with (root / "calls.jsonl").open("a") as file:
    file.write(json.dumps({"pid": os.getpid(), "same_session": resume and session in args, "args": args,
                          "brief_matches": all(text in prompt for text in
                               ("Turn: 2", "합성 목표", "합성 노트", "합성 지시", "git status --short",
                                os.environ["TEAM_UP_DB"]))}) + "\\n")
if not resume:
    sessions = Path(os.environ["CODEX_HOME"]) / "sessions"
    sessions.mkdir(parents=True)
    (sessions / f"rollout-fixture-{session}.jsonl").write_text(json.dumps({
        "type": "session_meta", "payload": {"id": session, "cwd": os.getcwd()}
    }) + "\\n")
if os.environ.get("FIXTURE_PAUSE"):
    (root / "ready").touch()
    while not (root / "released").exists():
        time.sleep(.01)
if os.environ.get("FIXTURE_DONE"):
    subprocess.run([sys.executable, os.environ["FIXTURE_SCRIPT"], "--db", os.environ["TEAM_UP_DB"],
                    "done", "1", "--turn", "1", "--evidence", os.environ["FIXTURE_DONE"]],
                   stdout=subprocess.DEVNULL, check=True)
for event in ({"type": "thread.started", "thread_id": session}, {"type": "turn.started"},
              {"type": "turn.completed"}):
    if event["type"] == "turn.completed" and os.environ.get("FIXTURE_BLOCK"):
        print(json.dumps({"type": "approval.required"}), flush=True)
    print(json.dumps(event), flush=True)
print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "turn.failed"}}), flush=True)
if os.environ.get("FIXTURE_TRUNCATE"):
    print('{"type":', end="", flush=True)
sys.exit(int(os.environ.get("FIXTURE_EXIT", "0")))
'''
