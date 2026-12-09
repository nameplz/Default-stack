import atexit
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
import json
import os
from pathlib import Path
import selectors
import signal
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
import threading
import time
import unittest
from urllib.parse import quote

from test_team_up_resume import SCRIPT, THREAD

_TRACK_WARM_CLI_SESSIONS = """
import os
import subprocess
import sys

sessions_fd = int(sys.argv.pop(2))
os.set_inheritable(sessions_fd, False)

def register_new_session():
    os.write(sessions_fd, f"{os.getpid()}\\n".encode("ascii"))
    os.setsid()

class TrackedPopen(subprocess.Popen):
    def __init__(self, *args, start_new_session=False, **kwargs):
        if start_new_session:
            kwargs["preexec_fn"] = register_new_session
        super().__init__(*args, **kwargs)

subprocess.Popen = TrackedPopen
"""

_WARM_CLI_SERVER = """
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sys

proto_in = os.fdopen(os.dup(0), "r", encoding="utf-8")
proto_out = os.fdopen(os.dup(1), "w", encoding="utf-8")
devnull_r = os.open(os.devnull, os.O_RDONLY)
devnull_w = os.open(os.devnull, os.O_WRONLY)
os.dup2(devnull_r, 0)
os.dup2(devnull_w, 1)
os.close(devnull_r)
os.close(devnull_w)

script = sys.argv[1]
sys.path.insert(0, str(Path(script).resolve().parent))
import team_up

for line in proto_in:
    request = json.loads(line)
    argv = request["argv"]
    stdout, stderr = io.StringIO(), io.StringIO()
    sys.argv = [script, *argv]
    try:
        os.chdir(request["cwd"])
        os.environ.clear()
        os.environ.update(request["env"])
        with redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                returncode = team_up.main(argv)
            except SystemExit as exc:
                returncode = exc.code if isinstance(exc.code, int) else 1
    finally:
        os.chdir("/")
    proto_out.write(json.dumps({"returncode": returncode, "stdout": stdout.getvalue(), "stderr": stderr.getvalue()}) + "\\n")
    proto_out.flush()
"""


class _WarmCli:
    def __init__(self, server_script=_WARM_CLI_SERVER):
        self.lock = threading.Lock()
        self.server_script = server_script
        self.process = None
        self.sessions = None

    def _kill(self, process):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except PermissionError:
            if process.poll() is None:
                raise
        process.wait()
        self.sessions.seek(0)
        for pid in self.sessions:
            with suppress(ProcessLookupError):
                os.killpg(int(pid), signal.SIGKILL)

    def close(self, *, kill=False):
        process, self.process = self.process, None
        if process is None:
            return
        with process.stdin, process.stdout, self.sessions:
            if kill:
                self._kill(process)
            else:
                process.stdin.close()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self._kill(process)
        self.sessions = None

    def _ensure(self):
        if self.process is None or self.process.poll() is not None:
            self.close()
            self.sessions = TemporaryFile(mode="w+b", buffering=0)
            fd = self.sessions.fileno()
            try:
                self.process = subprocess.Popen(
                    [sys.executable, "-c", _TRACK_WARM_CLI_SESSIONS + self.server_script, str(SCRIPT), str(fd)],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    bufsize=0,
                    pass_fds=(fd,),
                    start_new_session=True,
                )
            except OSError:
                self.sessions.close()
                raise
            os.set_blocking(self.process.stdin.fileno(), False)
            os.set_blocking(self.process.stdout.fileno(), False)
        return self.process

    def _write_all(self, fd, data, deadline, command, timeout):
        written = 0
        with selectors.DefaultSelector() as selector:
            selector.register(fd, selectors.EVENT_WRITE)
            while written < len(data):
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise subprocess.TimeoutExpired(command, timeout)
                try:
                    written += os.write(fd, data[written:])
                except BlockingIOError:
                    continue

    def _read_line(self, fd, deadline, command, timeout):
        chunks = bytearray()
        with selectors.DefaultSelector() as selector:
            selector.register(fd, selectors.EVENT_READ)
            while b"\n" not in chunks:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise subprocess.TimeoutExpired(command, timeout)
                try:
                    chunk = os.read(fd, 65536)
                except BlockingIOError:
                    continue
                if not chunk:
                    raise EOFError(f"Warm CLI closed before a complete reply for {command!r}")
                chunks.extend(chunk)
        return bytes(chunks).split(b"\n", 1)[0]

    def run(self, command, argv, cwd, env, timeout=15):
        deadline = time.monotonic() + timeout
        process = self._ensure()
        encoded = (json.dumps({"argv": argv, "cwd": str(cwd), "env": env}) + "\n").encode("utf-8")
        try:
            self._write_all(process.stdin.fileno(), encoded, deadline, command, timeout)
            line = self._read_line(process.stdout.fileno(), deadline, command, timeout)
            payload = json.loads(line)
            if time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(command, timeout)
        except (OSError, EOFError, ValueError, subprocess.TimeoutExpired):
            self.close(kill=True)
            raise
        self.sessions.seek(0)
        self.sessions.truncate()
        return subprocess.CompletedProcess(command, payload["returncode"], payload["stdout"], payload["stderr"])


_WARM_CLI = _WarmCli()
atexit.register(_WARM_CLI.close)


FIXTURES = Path(__file__).with_name("fixtures") / "worker-exits.json"
FAKE_WORKER = """
import json
import os
from pathlib import Path
import re
import sys
import time

worker = Path(sys.argv[0]).name
session = os.environ["FIXTURE_THREAD"]
args = sys.argv[1:]
resume = session in args
stdin = sys.stdin.read()
prompt = args[args.index("-p") + 1] if worker == "agy" else stdin
root = Path(os.environ["HOME"])
entry = {"worker": worker, "pid": os.getpid(), "same_session": resume, "args": args,
         "new_brief": all(term in prompt for term in ("Turn: 2", "합성 노트", "합성 지시", "합성 검증"))}
if worker in ("agy", "grok"):
    entry.update(stdin=stdin, worktree=os.getcwd())
with (root / "calls.jsonl").open("a") as file:
    print(json.dumps(entry), file=file)
mode = os.environ.get("FIXTURE_MODE", "normal")
if worker == "agy":
    code = {"bootstrap": 1, "usage": 2, "timeout": 3, "failure": 1, "nonzero": 1, "empty": 2}.get(mode, 0)
    if not resume and mode not in ("bootstrap", "usage", "empty"):
        conv = root / ".gemini" / "antigravity-cli" / "conversations" / f"{session}.db"
        conv.parent.mkdir(parents=True, exist_ok=True)
        conv.touch()
    if mode not in ("bootstrap", "usage", "empty"):
        print(json.dumps({"event": "init", "conversation_id": session}))
        if mode == "truncated":
            print('{"event":', end="", flush=True)
        else:
            print(json.dumps({"event": "step_update", "step_update": {
                "conversation_id": session, "state": "DONE", "step_type": "user_input",
            }}))
            if mode == "tool-error":
                print(json.dumps({"event": "step_update", "step_update": {
                    "conversation_id": session, "state": "ERROR", "step_type": "tool",
                    "tool_info": {"error": {"type": "TOOL_ERROR", "message": "file does not exist"}},
                }}))
            elif mode == "non-tool-error":
                print(json.dumps({"event": "step_update", "step_update": {
                    "conversation_id": session, "state": "ERROR", "step_type": "planner",
                    "error": {"type": "TOOL_ERROR", "message": "file does not exist"},
                }}))
            elif mode == "tool-permission-error":
                print(json.dumps({"event": "step_update", "step_update": {
                    "conversation_id": session, "state": "ERROR", "step_type": "tool",
                    "tool_info": {"error": {"type": "TOOL_ERROR", "message": "permission check failed: denied"}},
                }}))
            elif mode in ("intermediate", "tool-other-error"):
                print(json.dumps({"event": "step_update", "step_update": {
                    "conversation_id": session, "state": "ERROR", "step_type": "tool",
                    "tool_info": {"error": {"type": "INTERNAL", "message": "transient error"}},
                }}))
            result = {"conversation_id": session, "status": "ERROR" if mode == "failure" else "SUCCESS"}
            if mode == "denial":
                result["denied_actions"] = [{"action": "write_file", "display_name": "Edit"}]
            if mode == "timeout":
                result.update(status="ERROR", finished_reason="print_timeout")
            if mode == "mismatch":
                result["conversation_id"] = "00000000-0000-0000-0000-000000000000"
            print(json.dumps({"event": "result", "result": result}))
    diagnostics = {
        "bootstrap": "ERROR loadCodeAssist HTTP 429",
        "usage": "flags provided but not defined: -unknown",
        "timeout": 'AGY_ERROR: {"status":"DEADLINE_EXCEEDED","reason":"print_timeout"}',
        "stderr": 'AGY_ERROR: {"status":"INTERNAL"}',
        "empty": 'AGY_ERROR: {"status":"INTERNAL"}',
        "warning": "Warning: 합성 진단",
    }
    if mode in diagnostics:
        print(diagnostics[mode], file=sys.stderr)
    time.sleep(.08)
    sys.exit(code)
f = json.loads(Path(os.environ["FIXTURE_EVENTS"]).read_text())[worker]
if not resume:
    workspace = re.sub(r"[^A-Za-z0-9-]", "-", os.getcwd())
    if worker == "codex":
        path = Path(os.environ["CODEX_HOME"]) / "sessions" / f"rollout-fixture-{session}.jsonl"
    elif worker == "claude":
        path = root / ".claude" / "projects" / workspace / f"{session}.jsonl"
    else:
        home = Path(os.environ.get("GROK_HOME", root / ".grok"))
        store = home / "agent-host" / "sessions" / session
        store.mkdir(parents=True, exist_ok=True)
        (store / "session.sqlite").touch()
        (home / "trusted_folders.toml").touch()
        path = store / "meta.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    metadata = {"sessionId": session, "workspacePaths": [os.getcwd()]} if worker == "grok" else {
        "type": "session_meta", "payload": {"id": session, "cwd": os.getcwd()},
    }
    path.write_text(json.dumps(metadata))
if mode == "limit":
    output = json.loads(Path(os.environ["FIXTURE_LIMIT_OUTPUT"]).read_text())
    for event in output["events"]:
        print(json.dumps(event).replace("SESSION", session), flush=True)
    print(output.get("stderr", ""), file=sys.stderr, end="", flush=True)
    time.sleep(.08)
    sys.exit(output["exit_code"])
events = f["failure" if mode == "failure" else "normal"]
if mode in ("denial", "intermediate"):
    events.insert(-1, f[mode])
if mode == "approval-required":
    events = events[:1]
    print("permission required: Execute example was not run, as a headless run cannot ask for approval",
          file=sys.stderr, flush=True)
if mode != "empty":
    for event in events:
        print(json.dumps(event).replace("SESSION", session), flush=True)
if mode == "truncated":
    print('{"type":', end="", flush=True)
if mode in ("hold", "hold-fail"):
    (root / "ready").touch()
    while not (root / "release").exists():
        time.sleep(.01)
if mode in ("failure", "stderr", "empty"):
    print("ActionRequiredError: 사용량 한도", file=sys.stderr, flush=True)
if mode == "warning":
    print("Warning: 합성 진단", file=sys.stderr, flush=True)
time.sleep(.08)
sys.exit(1 if mode in ("failure", "nonzero", "empty", "hold-fail") else 0)
"""


class AutoHostFixture:
    def start(self, worker="codex", *, auto=True, slots=1, model=None, effort=None):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "repo"
        self.state = self.root / "state"
        self.state.mkdir(mode=0o700)
        self.db = self.state / "run.db"
        self.brief = self.state / "brief.txt"
        self.brief.write_text("합성 입력\n")
        bindir = self.root / "bin"
        bindir.mkdir()
        for name in ("claude", "codex", "agent-host", "agy"):
            path = bindir / name
            path.write_text(f"#!{sys.executable}\n" + FAKE_WORKER)
            path.chmod(0o700)
        (bindir / "grok").symlink_to("agent-host")
        ps = bindir / "ps"
        ps.write_text("#!/bin/sh\nprintf 'fixture-process-%s\\n' \"$2\"\n")
        ps.chmod(0o700)
        self.env = dict(os.environ, PATH=f"{bindir}{os.pathsep}{os.environ['PATH']}",
                        HOME=str(self.root), TEAM_UP_DB=str(self.db), CODEX_HOME=str(self.root / ".codex"),
                        GROK_HOME=str(self.root / "grok-home"),
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", FIXTURE_THREAD=THREAD,
                        FIXTURE_EVENTS=str(FIXTURES))
        self.env.pop("CODEX_SANDBOX", None)
        self.git("init", "-qb", "main", self.repo, cwd=self.root)
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "-qm", "합성 커밋", "--allow-empty")
        self.head = self.git("rev-parse", "HEAD").strip()
        self.cli("init")
        opts = ("--auto-continue",) if auto else ()
        run = self.cli("run-create", "--goal", "합성 실행", "--slots", slots, "--claude-slots", 1, *opts)
        self.assertEqual(run["auto_continue"], auto)
        self.dispatch = self.add_worker(worker, "worker", model=model, effort=effort)
        self.cli("note", 1, "합성 노트")
        self.cli("instruct", self.dispatch, "합성 지시")

    def git(self, *args, cwd=None):
        return subprocess.check_output(["git", *map(str, args)], cwd=cwd or self.repo, env=self.env, text=True)

    def add_worker(self, worker, branch, run=1, *, model=None, effort=None):
        tree = self.root / branch
        self.git("worktree", "add", "-qb", branch, tree)
        extra = []
        if model is not None:
            extra += ["--model", model]
        if effort is not None:
            extra += ["--effort", effort]
        task = self.cli("task-create", run, "--worker", worker, "--goal", "합성 목표",
                        "--scope", "read-only", "--evidence", "합성 검증", *extra)["id"]
        dispatch = self.cli("reserve", run, "--task", task, "--worktree", tree, "--branch", branch)["id"]
        self.cli("begin", dispatch)
        return dispatch

    def command(self, *args, mode="normal"):
        command = [sys.executable, str(SCRIPT), "--db", str(self.db), *map(str, args)]
        return command, dict(cwd=self.repo, env=dict(self.env, FIXTURE_MODE=mode), text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def cli(self, *args, code=0, mode="normal"):
        command, kwargs = self.command(*args, mode=mode)
        if (Path(command[1]).resolve() == SCRIPT.resolve()
                and (not args or str(args[0]) != "wait")
                and _WARM_CLI.lock.acquire(blocking=False)):
            try:
                result = _WARM_CLI.run(command, command[2:], kwargs["cwd"], kwargs["env"], timeout=15)
            finally:
                _WARM_CLI.lock.release()
        else:
            result = subprocess.run(command, **kwargs, timeout=15)
        self.assertEqual(result.returncode, code, result.stderr or result.stdout)
        return result.stderr if code else json.loads(result.stdout)

    def host(self, turn=1, *options, mode="normal"):
        return self.cli("worker-turn", self.dispatch, "--turn", turn, "--host-approved", *options, mode=mode)

    def first(self, mode="normal"):
        return self.host(1, "--brief-file", self.brief, "--verify-command", "합성 검증", mode=mode)

    def reconcile(self, turn=1):
        return self.cli("worker-reconcile", self.dispatch, "--turn", turn)

    def claim(self, owner="coordinator", *options, code=0, turn=1):
        return self.cli("resume-same", self.dispatch, "--turn", turn, "--claim", owner, "--host-approved",
                        "--confirmed-head", self.head, "--side-effects-checked", *options, code=code)

    def calls(self):
        path = self.root / "calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def save(self, name, data):
        if directory := os.environ.get("VERIFY_TEAM_UP_AUTO_EVIDENCE"):
            (Path(directory) / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


class AutoContinueTest(AutoHostFixture, unittest.TestCase):
    def test_agy_launch_and_question_follow_up_replay_sandbox_flags(self):
        self.start("agy")
        self.brief.write_text("합성 입력\n두 번째 줄\n")
        self.first()
        prompt = self.cli("record", self.dispatch, "--turn", 1, "Which path?")
        first = self.reconcile()
        self.assertEqual((first["phase"], first["session"], first["exit_code"]), ("waiting", THREAD, 0))
        self.cli("answer", prompt["id"], "Use path A")
        self.cli("begin", self.dispatch)
        self.brief.write_text("Use path A\n")
        self.host(2, "--brief-file", self.brief)
        second = self.reconcile(2)
        self.assertEqual((second["phase"], second["outcome"], second["session"]), ("resume-pending", "incomplete", THREAD))
        attempts = self.cli("status", 1)["resume_attempts"]
        self.assertEqual(len(attempts), 1)
        self.assertEqual((attempts[0]["from_turn"], attempts[0]["next_turn"], attempts[0]["mode"], attempts[0]["state"]),
                         (2, 3, "auto", "pending"))
        settings = json.dumps({
            "toolPermission": "proceed-in-sandbox",
            "permissions": {"allow": [f"write_file({self.state})"]},
        })
        flags = ["--sandbox", "--disable-slash-commands", "--mode", "accept-edits", "--settings", settings,
                 "--output-format", "stream-json",
                 "--print-timeout", "1800s", "--add-dir", str(self.state),
                 "--add-dir", str(SCRIPT.parent), "--add-dir", str(self.repo / ".git")]
        first_call, second_call = self.calls()
        self.assertEqual(first_call["args"], flags + ["-p", "합성 입력\n두 번째 줄\n"])
        self.assertEqual(second_call["args"], flags + ["--conversation", THREAD, "-p", "Use path A\n"])
        for call in (first_call, second_call):
            self.assertEqual(call["stdin"], "")
            self.assertEqual(call["worktree"], str(self.root / "worker"))
        self.save("agy-question-follow-up", {"calls": self.calls(), "first": first, "second": second})

    def test_agy_abnormal_exits_do_not_schedule_resumes(self):
        evidence = {}
        for mode, code, session, terminal, outcome in (
            ("bootstrap", 1, None, "worker-error", "start-failed"),
            ("usage", 2, None, "invalid-output", "failure"),
            ("timeout", 3, THREAD, "print-timeout", "failure"),
            ("denial", 0, THREAD, "approval-blocked", "failure"),
            ("stderr", 0, THREAD, "worker-error", "failure"),
            ("mismatch", 0, THREAD, "invalid-output", "failure"),
        ):
            with self.subTest(mode=mode):
                self.start("agy")
                path = Path(self.first(mode)["evidence_dir"])
                report = json.loads((path / "exit.json").read_bytes())
                self.assertEqual((report["code"], report["terminal"]), (code, terminal))
                dispatch = self.reconcile()
                self.assertEqual((dispatch["outcome"], dispatch["session"]), (outcome, session))
                status = self.cli("status", 1)
                self.assertEqual(status["resume_attempts"], [])
                self.assertEqual(status["due_resumes"], [])
                evidence[mode] = {"exit": report, "dispatch": dispatch, "worker_exits": status["worker_exits"]}
        self.save("agy-abnormal-exits", evidence)

    def test_success_with_stderr_warning_can_reserve(self):
        for worker in ("claude", "codex", "agy"):
            with self.subTest(worker=worker):
                self.start(worker)
                self.first("warning")
                self.assertEqual(self.reconcile()["phase"], "resume-pending")
                status = self.cli("status", 1)
                self.assertEqual(status["worker_exits"][0]["usage_limit"]["kind"], "other")
                self.assertEqual(status["due_resumes"][0]["dispatch_id"], self.dispatch)

    def test_stopped_exit_recovers_host_crash_after_runtime_is_written(self):
        for turn in (1, 2):
            with self.subTest(turn=turn):
                self.start()
                if turn == 2:
                    self.first()
                    self.reconcile()
                    token = self.claim()["token"]
                    launch = exit_options = ("--token", token)
                else:
                    launch = ("--brief-file", self.brief, "--verify-command", "합성 검증")
                    exit_options = ()
                harness = '''
import os
from pathlib import Path
import sys

script = sys.argv.pop(1)
sys.path.insert(0, str(Path(script).parent))
import team_up
team_up.host_terminal = lambda *args: os._exit(90)
sys.exit(team_up.main())
'''
                command, options = self.command("worker-turn", self.dispatch, "--turn", turn,
                                                "--host-approved", *launch)
                launcher = subprocess.run([command[0], "-c", harness, *command[1:]], **options, timeout=15)
                self.assertEqual(launcher.returncode, 90, launcher.stderr)
                journal = self.state / ".run.db.turns" / f"d{self.dispatch}-t{turn}"
                runtime = json.loads((journal / "runtime.json").read_text())
                self.assertFalse((journal / "exit.json").exists())
                with self.assertRaises(ProcessLookupError):
                    os.kill(runtime["pid"], 0)
                unconfirmed = self.reconcile(turn)
                self.assertEqual(unconfirmed["phase"], "running")
                task = self.cli("task-create", 1, "--worker", "codex", "--goal", "합성 슬롯",
                                "--scope", "read-only", "--evidence", "합성 검증")["id"]
                self.assertFalse(self.cli("reserve", 1, "--task", task))
                self.cli("stop", self.dispatch)
                self.cli("exited", self.dispatch, "--turn", turn, "--code", 1, *exit_options, code=1)
                runtime_file = journal / "runtime.json"
                runtime_file.write_text(json.dumps({**runtime, "pid": os.getpid()}))
                try:
                    error = self.cli("exited", self.dispatch, "--turn", turn, "--code", 1,
                                     "--stopped", *exit_options, code=1)
                    self.assertIn("still exists", error)
                finally:
                    runtime_file.write_text(json.dumps(runtime))
                self.assertEqual(self.reconcile(turn)["phase"], "running")
                finished = self.cli("exited", self.dispatch, "--turn", turn, "--code", 1,
                                    "--stopped", *exit_options)
                self.assertEqual((finished["phase"], finished["outcome"]), ("closed", "stopped"))
                self.assertEqual(unconfirmed["action_reason"], "runtime-unconfirmed")
                self.assertEqual(self.cli("exited", self.dispatch, "--turn", turn, "--code", 1,
                                          "--stopped", *exit_options)["phase"], "closed")
                self.assertTrue(self.cli("reserve", 1, "--task", task))

    def test_manual_resume_reuses_expired_or_failed_reservation(self):
        for state in ("expired", "failed"):
            with self.subTest(state=state):
                self.start()
                self.first()
                self.reconcile()
                if state == "expired":
                    old_token = self.claim()["token"]
                    with sqlite3.connect(self.db) as db:
                        db.execute("UPDATE resume_attempts SET resume_after = 0, deadline = 1")
                else:
                    old_token = None
                    self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                             "commit", "--allow-empty", "-qm", "합성 HEAD 변경", cwd=self.root / "worker")
                    self.claim(code=1)
                    self.git("reset", "--hard", self.head, cwd=self.root / "worker")
                self.assertEqual(self.cli("status", 1)["resume_attempts"][0]["state"], state)
                reserved = self.cli("resume-same", self.dispatch, "--turn", 1, "--confirmed-head", self.head,
                                    "--side-effects-checked")
                self.assertEqual(reserved["phase"], "resume-pending")
                token = self.cli("resume-same", self.dispatch, "--turn", 1, "--claim", "manual",
                                 "--host-approved")["token"]
                if old_token:
                    self.cli("worker-turn", self.dispatch, "--turn", 2, "--token", old_token,
                             "--host-approved", code=1)
                self.host(2, "--token", token)
                resumed = self.reconcile(2)
                self.assertEqual(resumed["session"], THREAD)
                if state == "expired":
                    self.assertEqual(resumed["phase"], "closed")
                self.assertEqual(len(self.calls()), 2)
                self.assertTrue(self.calls()[1]["same_session"])

    def test_wait_returns_when_another_dispatch_releases_auto_run_slot(self):
        for auto in (True, False):
            with self.subTest(auto=auto):
                self.start(auto=auto, slots=2)
                other = self.add_worker("codex", "other")
                current = self.cli("wait", 1, "--timeout", 0)
                self.cli("ack", 1, current["cursor"])
                command, options = self.command("wait", 1, "--timeout", 3600)
                with subprocess.Popen(command, **options) as waiter:
                    try:
                        with self.assertRaises(subprocess.TimeoutExpired):
                            waiter.communicate(timeout=.25)
                        self.cli("exited", other, "--turn", 1, "--code", 0)
                        if auto:
                            stdout, stderr = waiter.communicate(timeout=3)
                            self.assertEqual(waiter.returncode, 0, stderr)
                            result = json.loads(stdout)
                            self.assertEqual(result["due_resumes"], [])
                            self.assertEqual([(event["kind"], event["dispatch_id"]) for event in result["events"]],
                                             [("exited", other)])
                        else:
                            with self.assertRaises(subprocess.TimeoutExpired):
                                waiter.communicate(timeout=.4)
                    finally:
                        if waiter.poll() is None:
                            waiter.kill()
                            waiter.communicate()

    def test_normal_worker_twice_exits_and_resumes_once_after_ack(self):
        for worker in ("claude", "codex", "cursor", "agy"):
            with self.subTest(worker=worker):
                self.start(worker)
                self.first()
                first = self.reconcile()
                self.assertEqual((first["id"], first["turn"], first["phase"]), (self.dispatch, 1, "resume-pending"))
                self.assertEqual(self.reconcile()["phase"], "resume-pending")
                wait = self.cli("wait", 1, "--timeout", 2)
                self.cli("ack", 1, wait["cursor"])
                due = self.cli("wait", 1, "--timeout", .3)["due_resumes"]
                self.assertEqual(due, wait["due_resumes"])
                self.assertEqual(due[0]["worker"], worker)
                with ThreadPoolExecutor(max_workers=2) as pool:
                    commands = [self.command("resume-same", self.dispatch, "--turn", 1, "--claim", owner,
                                             "--host-approved", "--confirmed-head", self.head, "--side-effects-checked")
                                for owner in ("pick-up-1", "pick-up-2")]
                    claims = list(pool.map(lambda cmd: subprocess.run(cmd[0], **cmd[1]), commands))
                self.assertEqual(sorted(result.returncode for result in claims), [0, 1])
                token = next(json.loads(x.stdout)["token"] for x in claims if x.returncode == 0)
                self.cli("instruct", self.dispatch, "합성 추가 지시")
                self.host(2, "--token", token)
                last = self.reconcile(2)
                self.assertEqual((last["id"], last["turn"], last["outcome"]), (self.dispatch, 2, "incomplete"))
                self.assertEqual(self.reconcile()["turn"], 2)
                self.cli("exited", self.dispatch, "--turn", 1, "--code", 1, "--host-evidence", code=1)
                status = self.cli("status", 1)
                self.assertEqual(len(status["resume_attempts"]), 1)
                self.assertIsNotNone(status["resume_attempts"][0]["authorized_at"])
                self.assertEqual(status["due_resumes"], [])
                self.assertEqual(last["session"], first["session"])
                calls = self.calls()
                self.assertEqual(len(calls), 2)
                self.assertTrue(calls[1]["same_session"] and calls[1]["new_brief"])
                self.save(f"normal-{worker}", {"calls": calls, "status": status, "due_after_ack": due})

    def test_grok_launch_and_question_follow_up(self):
        self.start("cursor")
        self.brief.write_text("--synthetic brief with Unicode: 합성 입력\n")
        self.first()
        prompt = self.cli("record", self.dispatch, "--turn", 1, "Which path?")
        first = self.reconcile()
        self.assertEqual((first["phase"], first["session"], first["exit_code"]), ("waiting", THREAD, 0))
        self.cli("answer", prompt["id"], "Use path A")
        self.cli("begin", self.dispatch)
        self.brief.write_text("Use path A\n")
        settings = Path(self.env["GROK_HOME"]) / "sandbox.toml"
        settings.touch()
        refused = self.cli("worker-turn", self.dispatch, "--turn", 2, "--host-approved",
                           "--brief-file", self.brief, code=1)
        self.assertIn("execution settings changed", refused)
        self.assertEqual(len(self.calls()), 1)
        settings.unlink()
        self.host(2, "--brief-file", self.brief)
        second = self.reconcile(2)
        self.assertEqual((second["phase"], second["session"]), ("resume-pending", THREAD))
        worker = str(self.root / "worker")
        flags = ["--cwd", worker, "--trust", "--permission-mode", "dontAsk", "--no-memory",
                 "--output-format", "stream-json"]
        first_call, second_call = self.calls()
        self.assertEqual(first_call["args"], flags + ["-p"])
        self.assertEqual(first_call["stdin"], "--synthetic brief with Unicode: 합성 입력\n")
        self.assertEqual(second_call["args"], flags + ["--resume", THREAD, "-p"])
        self.assertEqual(second_call["stdin"], "Use path A\n")
        for call in (first_call, second_call):
            self.assertEqual(call["worker"], "grok")
            self.assertEqual(call["worktree"], worker)
        self.assertEqual([report["adapter"] for report in self.cli("status", 1)["worker_exits"]],
                         ["grok-stream-json-v1"] * 2)
        self.save("grok-question-follow-up", {"calls": self.calls(), "first": first, "second": second})

    def test_grok_permissions_do_not_schedule_resumes(self):
        evidence = {}
        for mode in ("denial", "approval-required"):
            with self.subTest(mode=mode):
                self.start("cursor")
                self.first(mode)
                final = self.reconcile()
                self.assertEqual((final["phase"], final["outcome"], final["exit_code"]), ("closed", "failure", 0))
                status = self.cli("status", 1)
                self.assertEqual(status["resume_attempts"], [])
                self.assertEqual(status["due_resumes"], [])
                report = status["worker_exits"][0]
                self.assertEqual((report["terminal"], report["usage_limit"]["kind"]),
                                 ("approval-blocked", "approval-blocked"))
                evidence[mode] = report
        self.save("grok-approval-blocked", evidence)

    def test_grok_resume_refuses_changed_settings_or_native_session(self):
        for case in ("worktree-policy", "main-grant", "sandbox", "hook", "overlay",
                     "other-workspace", "missing-store"):
            with self.subTest(case=case):
                self.start("cursor")
                home = Path(self.env["GROK_HOME"])
                overlay = self.root / "overlay.toml"
                if case == "overlay":
                    self.env["GROK_CONFIG_PATH"] = str(overlay)
                    overlay.write_text('[models]\ndefault = "fixture-before"\n')
                self.first()
                self.assertEqual(self.reconcile()["phase"], "resume-pending")
                session = home / "agent-host" / "sessions" / THREAD
                if case == "other-workspace":
                    (session / "meta.json").write_text(json.dumps({
                        "sessionId": THREAD, "workspacePaths": [str(self.repo)],
                    }))
                elif case == "missing-store":
                    (session / "session.sqlite").unlink()
                elif case == "sandbox":
                    self.env["GROK_SANDBOX"] = "workspace"
                elif case == "overlay":
                    overlay.write_text('[models]\ndefault = "fixture-after"\n')
                elif case == "hook":
                    hooks = self.root / "worker" / ".grok/hooks"
                    hooks.mkdir(parents=True)
                    (hooks / "session-start.json").write_text("{}\n")
                else:
                    settings = {
                        "worktree-policy": self.root / "worker" / ".grok/config.toml",
                        "main-grant": home / "sessions" / quote(str(self.repo), safe="") / "permission_cli.toml",
                    }[case]
                    settings.parent.mkdir(parents=True, exist_ok=True)
                    settings.write_text("[permission]\ndeny = ['Bash']\n")
                self.claim(code=1)
                self.assertEqual(len(self.calls()), 1)
                attempt = self.cli("status", 1)["resume_attempts"][0]
                self.assertEqual((attempt["state"], attempt["action_reason"]), ("failed", "resume-context-changed"))

    def test_legacy_cursor_journal_keeps_its_adapter_and_cannot_schedule_resume(self):
        self.start("cursor")
        path = Path(self.first()["evidence_dir"])
        host_file = path / "host.json"
        host = json.loads(host_file.read_bytes())
        del host["adapter"]
        host_file.write_text(json.dumps(host))
        first = self.reconcile()
        self.assertEqual(first["phase"], "closed")
        self.assertEqual(self.reconcile(), first)
        status = self.cli("status", 1)
        self.assertEqual(status["worker_exits"][0]["adapter"], "cursor-stream-json-v1")
        self.assertEqual(status["resume_attempts"], [])
        self.assertEqual(status["due_resumes"], [])

    def test_unsafe_results_do_not_reserve(self):
        for worker in ("claude", "codex", "cursor", "agy"):
            evidence = {}
            for mode in ("denial", "failure", "stderr", "intermediate", "nonzero", "empty", "truncated"):
                with self.subTest(worker=worker, mode=mode):
                    self.start(worker)
                    self.first(mode)
                    final = self.reconcile()
                    self.assertEqual((final["phase"], final["outcome"]), ("closed", "failure"))
                    status = self.cli("status", 1)
                    self.assertEqual(status["due_resumes"], [])
                    self.assertEqual(status["resume_attempts"], [])
                    self.assertEqual(len(self.calls()), 1)
                    evidence[mode] = status["worker_exits"][0]
            self.save(f"failure-{worker}", evidence)

    def test_slots_block_wait_until_released(self):
        for slots in (1, 2):
            with self.subTest(slots=slots):
                self.start("claude", slots=slots)
                self.first()
                self.reconcile()
                occupant = self.add_worker("claude", "occupant")
                separate = self.cli("wait", 1, "--timeout", 0)
                self.cli("ack", 1, separate["cursor"])
                before = len(self.calls())
                durations = []
                for _ in range(3):
                    start = time.monotonic()
                    self.assertEqual(self.cli("wait", 1, "--timeout", .25)["due_resumes"], [])
                    durations.append(time.monotonic() - start)
                self.assertGreaterEqual(min(durations), .23)
                self.assertEqual(len(self.calls()) - before, 0)
                self.claim(code=1)
                html = self.root / "board.html"
                self.cli("board", 1, "--html", html)
                self.assertIn("자동 재개 슬롯 대기", html.read_text())
                with ThreadPoolExecutor(max_workers=1) as pool:
                    pending = pool.submit(self.cli, "wait", 1, "--timeout", 3)
                    self.cli("exited", occupant, "--turn", 1, "--code", 0)
                    self.assertEqual(pending.result()["due_resumes"][0]["dispatch_id"], self.dispatch)
                token = self.claim()["token"]
                self.host(2, "--token", token)
                self.reconcile(2)
                self.assertEqual(len(self.calls()), before + 1)
                self.save(f"slots-{slots}", {"wait_seconds": durations, "immediate_returns": 0,
                                           "extra_worker_calls_while_full": 0, "worker_calls": self.calls()})

    def test_action_defer_and_expiry(self):
        self.start()
        self.first()
        self.reconcile()
        self.cli("resume-same", self.dispatch, "--turn", 1, "--claim", "unapproved", code=1)
        deferred = self.cli("resume-same", self.dispatch, "--turn", 1, "--defer", "side-effects-unconfirmed")
        self.assertEqual(deferred["action_reason"], "side-effects-unconfirmed")
        self.assertEqual(self.cli("wait", 1, "--timeout", .1)["due_resumes"], [])
        self.assertEqual(self.cli("status", 1)["resume_attempts"][0]["action_reason"], deferred["action_reason"])
        attempted = self.claim()["token"]
        self.cli("resume-same", self.dispatch, "--turn", 1, "--release-token", attempted)
        self.assertEqual(self.cli("status", 1)["resume_attempts"][0]["action_reason"], "host-approval-required")
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE resume_attempts SET resume_after = 0, deadline = 1")
        expired = self.cli("status", 1)
        self.assertEqual(expired["resume_attempts"][0]["state"], "expired")
        self.assertEqual(expired["dispatches"][0]["phase"], "closed")
        self.assertEqual(len(self.calls()), 1)
        self.save("deferred-expired", expired)

    def test_no_opt_in_preserves_wait_contract(self):
        self.start(auto=False)
        self.first()
        self.assertEqual(self.reconcile()["phase"], "closed")
        start = time.monotonic()
        result = self.cli("wait", 1, "--timeout", .25)
        elapsed = time.monotonic() - start
        self.assertGreaterEqual(elapsed, .23)
        self.assertEqual(set(result), {"events", "cursor"})
        self.assertEqual(len(self.calls()), 1)
        self.save("disabled", {"wait_seconds": elapsed, "wait": result, "calls": self.calls()})

    def test_host_has_not_closed_and_questions_have_priority(self):
        self.start("claude")
        command, options = self.command("worker-turn", self.dispatch, "--turn", 1, "--host-approved",
                                        "--brief-file", self.brief, mode="hold-fail")
        with subprocess.Popen(command, **options) as running:
            try:
                end = time.monotonic() + 5
                while not (self.root / "ready").exists():
                    self.assertLess(time.monotonic(), end)
                    time.sleep(.01)
                question = self.cli("record", self.dispatch, "--turn", 1, "합성 질문")
                self.cli("answer", question["id"], "합성 답변")
                self.cli("turn-ended", self.dispatch, "--turn", 1)
                self.cli("exited", self.dispatch, "--turn", 1, "--code", 1, "--host-evidence", code=1)
                self.assertEqual(self.cli("wait", 1, "--timeout", .15)["due_resumes"], [])
            finally:
                (self.root / "release").touch()
                running.communicate(timeout=10)
        self.assertEqual(running.returncode, 0)
        final = self.reconcile()
        self.assertEqual((final["phase"], final["exit_code"]), ("waiting", 1))
        status = self.cli("status", 1)
        self.assertEqual(status["resume_attempts"], [])
        self.assertEqual(status["messages"][-1]["answer"], "합성 답변")
        self.save("answer-before-exit", status)
        self.assertEqual(len(self.calls()), 1)


    def test_question_follow_up_can_create_first_auto_reservation(self):
        self.start("claude")
        self.first()
        question = self.cli("record", self.dispatch, "--turn", 1, "합성 질문")
        self.assertEqual(self.reconcile()["phase"], "waiting")
        self.cli("answer", question["id"], "합성 답변")
        self.cli("begin", self.dispatch)
        self.host(2, "--brief-file", self.brief, "--verify-command", "합성 검증")
        self.assertEqual(self.reconcile(2)["phase"], "resume-pending")
        token = self.claim(turn=2)["token"]
        self.host(3, "--token", token)
        self.assertEqual(self.reconcile(3)["outcome"], "incomplete")
        self.assertEqual([call["same_session"] for call in self.calls()], [False, True, True])
        self.save("manual-question-follow-up", self.cli("status", 1))

    def test_uncreated_follow_up_releases_slot(self):
        for follow_up in ("question", "completion"):
            with self.subTest(follow_up=follow_up):
                self.start("claude")
                self.first()
                if follow_up == "question":
                    question = self.cli("record", self.dispatch, "--turn", 1, "합성 질문")
                    self.assertEqual(self.reconcile()["phase"], "waiting")
                    self.cli("answer", question["id"], "합성 답변")
                else:
                    report = {"status": "success", "result": "합성 완료", "changed_code": False,
                              "verification": [{"command": "true", "exit_code": 0, "location": "일회용"}]}
                    self.cli("done", self.dispatch, "--turn", 1, "--evidence", json.dumps(report))
                    self.assertEqual(self.reconcile()["outcome"], "success")
                    self.cli("instruct", self.dispatch, "완료 후 수정")
                self.assertEqual(self.cli("begin", self.dispatch)["turn"], 2)
                task = self.cli("task-create", 1, "--worker", "claude", "--goal", "다음 작업",
                                "--scope", "read-only", "--evidence", "합성 검증")["id"]
                self.assertIsNone(self.cli("reserve", 1, "--task", task))
                (self.root / "bin" / "claude").write_text(f"#!{self.root / 'missing-interpreter'}\n")
                host = self.host(2, "--brief-file", self.brief)
                observed = json.loads((Path(host["evidence_dir"]) / "exit.json").read_text())
                self.assertIs(observed["created"], False)
                result = self.reconcile(2)
                self.assertEqual((result["phase"], result["outcome"], result["exit_code"]),
                                 ("closed", "incomplete", 127))
                self.assertEqual(self.reconcile(2), result)
                self.assertEqual(len(self.calls()), 1)
                self.assertEqual(self.cli("reserve", 1, "--task", task)["task_id"], task)
                status = self.cli("status", 1)
                self.assertEqual(status["resume_attempts"], [])
                self.save(f"uncreated-{follow_up}-follow-up", status)

    def test_abandon_overrides_done_on_host_exit_and_blocks_dependent(self):
        self.start()
        task = self.cli("status", 1)["tasks"][0]["id"]
        dependent = self.cli("task-create", 1, "--worker", "codex", "--goal", "완료 후 작업",
                             "--scope", "read-only", "--evidence", "합성 검증", "--after", task)["id"]
        report = {"status": "success", "result": "합성 완료", "changed_code": False,
                  "verification": [{"command": "true", "exit_code": 0, "location": "일회용"}]}
        command, options = self.command("worker-turn", self.dispatch, "--turn", 1, "--host-approved",
                                        "--brief-file", self.brief, mode="hold")
        with subprocess.Popen(command, **options) as running:
            try:
                end = time.monotonic() + 5
                while not (self.root / "ready").exists():
                    self.assertLess(time.monotonic(), end)
                    time.sleep(.01)
                self.cli("done", self.dispatch, "--turn", 1, "--evidence", json.dumps(report))
                self.assertIsNotNone(self.cli("status", 1)["tasks"][0]["completed_at"])
                self.cli("abandon", self.dispatch, "--reason", "완료 결과 폐기")
            finally:
                (self.root / "release").touch()
                running.communicate(timeout=10)
        self.assertEqual(running.returncode, 0)
        result = self.reconcile()
        status = self.cli("status", 1)
        reservation = self.cli("reserve", 1, "--task", dependent)
        self.assertEqual((result["phase"], result["outcome"], status["tasks"][0]["completed_at"], reservation),
                         ("closed", "abandoned", None, None))
        self.assertEqual(result["evidence"], report)
        self.assertEqual(self.reconcile(), result)
        self.save("abandoned-completion", status)

    def write_agy_settings(self, payload):
        path = self.root / ".gemini" / "antigravity-cli" / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8")

    def write_agy_summary(self, *, killed=0, uris=None, schema=None):
        path = self.root / ".gemini" / "antigravity-cli" / "conversation_summaries.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(path) as db:
            if schema is not None:
                db.execute(schema)
                return
            db.execute(
                "CREATE TABLE conversation_summaries "
                "(conversation_id TEXT PRIMARY KEY, killed INTEGER, workspace_uris TEXT)"
            )
            db.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?)",
                (THREAD, killed, json.dumps(uris)),
            )

    def test_agy_settings_and_env_context_changes(self):
        base = {
            "colorScheme": "dark",
            "trustedWorkspaces": ["/tmp/before"],
            "model": "gemini-pro",
            "modelProvider": "google",
            "permissions": {"allow": ["read_file"]},
        }
        self.start("agy")
        self.write_agy_settings(base)
        self.first()
        self.assertEqual(self.reconcile()["phase"], "resume-pending")
        self.write_agy_settings({**base, "colorScheme": "light", "trustedWorkspaces": ["/tmp/after"]})
        token = self.claim()["token"]
        self.host(2, "--token", token)
        self.assertEqual(self.reconcile(2)["outcome"], "incomplete")
        self.assertEqual(len(self.calls()), 2)

        for label, mutated in (
            ("model", {**base, "model": "gemini-flash"}),
            ("modelProvider", {**base, "modelProvider": "vertex"}),
            ("permissions", {**base, "permissions": {"allow": ["write_file"]}}),
            ("broken-json", "{broken"),
        ):
            with self.subTest(change=label):
                self.start("agy")
                self.write_agy_settings(base)
                self.first()
                self.assertEqual(self.reconcile()["phase"], "resume-pending")
                self.write_agy_settings(mutated)
                self.claim(code=1)
                attempt = self.cli("status", 1)["resume_attempts"][0]
                self.assertEqual((attempt["state"], attempt["action_reason"]), ("failed", "resume-context-changed"))

        with self.subTest(change="GEMINI_API_KEY"):
            self.start("agy")
            self.env["GEMINI_API_KEY"] = "fixture-key-before"
            self.first()
            self.assertEqual(self.reconcile()["phase"], "resume-pending")
            self.env["GEMINI_API_KEY"] = "fixture-key-after"
            self.claim(code=1)
            attempt = self.cli("status", 1)["resume_attempts"][0]
            self.assertEqual((attempt["state"], attempt["action_reason"]), ("failed", "resume-context-changed"))

    def test_agy_session_validation_blocks_invalid_and_allows_valid(self):
        with self.subTest(case="missing-db"):
            self.start("agy")
            self.first()
            self.assertEqual(self.reconcile()["phase"], "resume-pending")
            (self.root / ".gemini" / "antigravity-cli" / "conversations" / f"{THREAD}.db").unlink()
            self.claim(code=1)
            attempt = self.cli("status", 1)["resume_attempts"][0]
            self.assertEqual((attempt["state"], attempt["action_reason"]), ("failed", "resume-context-changed"))

        with self.subTest(case="pb-fallback"):
            self.start("agy")
            self.first()
            self.assertEqual(self.reconcile()["phase"], "resume-pending")
            conv_dir = self.root / ".gemini" / "antigravity-cli" / "conversations"
            (conv_dir / f"{THREAD}.db").unlink()
            (conv_dir / f"{THREAD}.pb").touch()
            self.assertTrue(self.claim()["token"])

        with self.subTest(case="killed-summary"):
            self.start("agy")
            self.first()
            self.assertEqual(self.reconcile()["phase"], "resume-pending")
            self.write_agy_summary(killed=1, uris=[(self.root / "worker").resolve().as_uri()])
            self.claim(code=1)
            attempt = self.cli("status", 1)["resume_attempts"][0]
            self.assertEqual((attempt["state"], attempt["action_reason"]), ("failed", "resume-context-changed"))

        with self.subTest(case="other-workspace-summary"):
            self.start("agy")
            self.first()
            self.assertEqual(self.reconcile()["phase"], "resume-pending")
            self.write_agy_summary(killed=0, uris=[(self.root / "other").resolve().as_uri()])
            self.claim(code=1)
            attempt = self.cli("status", 1)["resume_attempts"][0]
            self.assertEqual((attempt["state"], attempt["action_reason"]), ("failed", "resume-context-changed"))

        with self.subTest(case="matching-workspace-summary"):
            self.start("agy")
            self.first()
            self.assertEqual(self.reconcile()["phase"], "resume-pending")
            self.write_agy_summary(killed=0, uris=[(self.root / "worker").resolve().as_uri()])
            self.assertTrue(self.claim()["token"])

        with self.subTest(case="schema-mismatch-summary"):
            self.start("agy")
            self.first()
            self.assertEqual(self.reconcile()["phase"], "resume-pending")
            self.write_agy_summary(schema="CREATE TABLE unrelated (foo TEXT)")
            self.assertTrue(self.claim()["token"])

        with self.subTest(case="invalid-workspace-uris"):
            self.start("agy")
            self.first()
            self.assertEqual(self.reconcile()["phase"], "resume-pending")
            self.write_agy_summary(killed=0, uris={"not": "a-list"})
            self.claim(code=1)
            attempt = self.cli("status", 1)["resume_attempts"][0]
            self.assertEqual((attempt["state"], attempt["action_reason"]), ("failed", "resume-context-changed"))

        with self.subTest(case="noncanonical-uuid"):
            self.start("agy")
            self.first()
            self.assertEqual(self.reconcile()["phase"], "resume-pending")
            upper = "AAAAAAAA-BBBB-4CCC-8DDD-EEEEEEEEEEEE"
            (self.root / ".gemini" / "antigravity-cli" / "conversations" / f"{upper}.db").touch()
            with sqlite3.connect(self.db) as db:
                db.execute("UPDATE dispatches SET session = ? WHERE id = ?", (upper, self.dispatch))
                db.execute("UPDATE resume_attempts SET session = ? WHERE dispatch_id = ?", (upper, self.dispatch))
                raw = db.execute(
                    "SELECT report FROM codex_turn_exits WHERE dispatch_id = ? AND turn = 1",
                    (self.dispatch,),
                ).fetchone()[0]
                report = json.loads(raw)
                report["session"] = upper
                db.execute(
                    "UPDATE codex_turn_exits SET report = ? WHERE dispatch_id = ? AND turn = 1",
                    (json.dumps(report), self.dispatch),
                )
            error = self.claim(code=1)
            self.assertIn("invalid", error)
            attempt = self.cli("status", 1)["resume_attempts"][0]
            self.assertEqual((attempt["state"], attempt["action_reason"]), ("failed", "resume-context-changed"))

    def test_agy_tool_error_recovery_and_non_recoverable_errors(self):
        with self.subTest(mode="tool-error"):
            self.start("agy")
            self.first("tool-error")
            reconciled = self.reconcile()
            self.assertEqual(reconciled["phase"], "resume-pending")
            status = self.cli("status", 1)
            self.assertEqual(status["worker_exits"][0]["terminal"], "result.success")
            self.assertEqual(len(status["resume_attempts"]), 1)

        for mode, terminal in (
            ("non-tool-error", "worker-error"),
            ("tool-permission-error", "approval-blocked"),
            ("tool-other-error", "worker-error"),
        ):
            with self.subTest(mode=mode):
                self.start("agy")
                self.first(mode)
                reconciled = self.reconcile()
                self.assertEqual((reconciled["phase"], reconciled["outcome"]), ("closed", "failure"))
                status = self.cli("status", 1)
                self.assertEqual(status["worker_exits"][0]["terminal"], terminal)
                self.assertEqual(status["resume_attempts"], [])
                self.assertEqual(status["due_resumes"], [])

    def test_worker_command_argv_for_all_workers_with_and_without_model_effort(self):
        scripts = str(SCRIPT.parent)
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        from team_up_host import worker_command

        worktree = Path("/tmp/fixture-worktree")
        state_dir = Path("/tmp/fixture-state")
        git_dir = Path("/tmp/fixture-git")
        dispatch = {"worktree": str(worktree), "review_main": 0}
        review_dispatch = {"worktree": str(worktree), "review_main": 1}

        for worker, effort_flags in (
            ("claude", ["--effort", "high"]),
            ("codex", ["-c", 'model_reasoning_effort="high"']),
            ("cursor", ["--reasoning-effort", "high"]),
            ("agy", ["--effort", "high"]),
        ):
            with self.subTest(worker=worker):
                plain = worker_command(worker, Path(f"/bin/{worker}"), dispatch, state_dir, git_dir, None, {})
                self.assertNotIn("--model", plain)
                self.assertNotIn("--effort", plain)
                self.assertNotIn("--reasoning-effort", plain)
                self.assertFalse(any("model_reasoning_effort" in item for item in plain))

                for session in (None, THREAD):
                    argv = worker_command(worker, Path(f"/bin/{worker}"), dispatch, state_dir, git_dir, session,
                                          {"model": "m-1", "effort": "high"})
                    model_idx = argv.index("--model")
                    self.assertEqual(argv[model_idx + 1], "m-1")
                    effort_idx = argv.index(effort_flags[0])
                    if worker == "codex":
                        self.assertIn("--ignore-user-config", argv)
                        self.assertIn('model_reasoning_effort="high"', argv)
                        if session is not None:
                            self.assertLess(model_idx, argv.index("resume"))
                            self.assertLess(argv.index('model_reasoning_effort="high"'), argv.index("resume"))
                    else:
                        self.assertEqual(argv[effort_idx:effort_idx + 2], effort_flags)
                    if worker == "cursor":
                        self.assertLess(model_idx, argv.index("-p"))
                        self.assertLess(effort_idx, argv.index("-p"))

        review_argv = worker_command("codex", Path("/bin/codex"), review_dispatch, state_dir, git_dir, THREAD,
                                     {"model": "o3", "effort": "medium"})
        self.assertIn("--ignore-user-config", review_argv)
        self.assertIn("--model", review_argv)
        self.assertEqual(review_argv[review_argv.index("--model") + 1], "o3")
        self.assertIn('model_reasoning_effort="medium"', review_argv)
        self.assertLess(review_argv.index("--model"), review_argv.index("resume"))
        self.assertLess(review_argv.index('model_reasoning_effort="medium"'), review_argv.index("resume"))

    def test_worker_context_changes_with_model_and_effort_for_all_workers(self):
        scripts = str(SCRIPT.parent)
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        from team_up_codex import host_context
        from team_up_host import worker_context

        self.start("codex")
        saved_env = dict(os.environ)
        os.environ.update(self.env)
        try:
            dispatch = {"worktree": str(self.root / "worker")}
            self.assertEqual(host_context()[2], host_context({})[2])
            for worker in ("claude", "codex", "cursor", "agy"):
                with self.subTest(worker=worker):
                    base = worker_context(worker, dispatch, {})[2]
                    with_model = worker_context(worker, dispatch, {"model": "m-1"})[2]
                    with_effort = worker_context(worker, dispatch, {"effort": "low"})[2]
                    with_both = worker_context(worker, dispatch, {"model": "m-1", "effort": "low"})[2]
                    with_other = worker_context(worker, dispatch, {"model": "m-1", "effort": "high"})[2]
                    self.assertEqual(len({base, with_model, with_effort, with_both, with_other}), 5)
        finally:
            os.environ.clear()
            os.environ.update(saved_env)

    def test_auto_continue_preserves_model_and_effort_and_refuses_changed_task(self):
        expected = {
            "claude": (["--model", "claude-sonnet-4-6"], ["--effort", "high"]),
            "codex": (["--model", "gpt-5-codex"], ["-c", 'model_reasoning_effort="high"']),
            "cursor": (["--model", "grok-4"], ["--reasoning-effort", "high"]),
            "agy": (["--model", "gemini-4-carbon-low"], ["--effort", "high"]),
        }
        for worker, (model_pair, effort_pair) in expected.items():
            with self.subTest(worker=worker, case="preserved"):
                self.start(worker, model=model_pair[1], effort="high")
                self.first()
                self.assertEqual(self.reconcile()["phase"], "resume-pending")
                token = self.claim()["token"]
                self.host(2, "--token", token)
                self.reconcile(2)
                calls = self.calls()
                self.assertEqual(len(calls), 2)
                for call in calls:
                    args = call["args"]
                    self.assertIn(model_pair[0], args)
                    self.assertEqual(args[args.index(model_pair[0]) + 1], model_pair[1])
                    if worker == "codex":
                        self.assertIn(effort_pair[1], args)
                    else:
                        idx = args.index(effort_pair[0])
                        self.assertEqual(args[idx:idx + 2], effort_pair)

            with self.subTest(worker=worker, case="refused-on-change"):
                self.start(worker, model=model_pair[1], effort="high")
                self.first()
                self.assertEqual(self.reconcile()["phase"], "resume-pending")
                with sqlite3.connect(self.db) as db:
                    db.execute("UPDATE tasks SET effort = 'low' WHERE id = 1")
                self.claim(code=1)
                attempt = self.cli("status", 1)["resume_attempts"][0]
                self.assertEqual((attempt["state"], attempt["action_reason"]), ("failed", "resume-context-changed"))


class WarmCliTest(unittest.TestCase):
    def test_partial_reply_eof_does_not_replay_request_or_extend_deadline(self):
        with TemporaryDirectory() as directory:
            count = Path(directory) / "calls"
            effect = f"""
from pathlib import Path
import sys, time

with Path({str(count)!r}).open("a") as calls:
    calls.write("call\\n")
time.sleep(.23)
"""
            server = _WarmCli(server_script="""
import json, sys
if json.loads(sys.stdin.readline())["argv"]:
    print('{"returncode":0,"stdout":"recovered","stderr":""}', flush=True)
    sys.exit()
""" + effect +
                              "print('{', end='', flush=True)")
            self.addCleanup(server.close, kill=True)
            server._ensure()
            command = [sys.executable, "-c", effect]
            started = time.monotonic()
            try:
                with self.assertRaises(EOFError):
                    server.run(command, [], directory, dict(os.environ), timeout=.35)
            finally:
                self.assertEqual((time.monotonic() - started < .45, count.read_text().splitlines()),
                                 (True, ["call"]))
            result = server.run(command, ["recover"], directory, dict(os.environ))
            self.assertEqual((result.returncode, result.stdout), (0, "recovered"))

    def test_warm_cli_timeout_kills_detached_worker_and_grandchild(self):
        with TemporaryDirectory() as directory:
            pids_file = Path(directory) / "pids"
            detached = """
import os, subprocess, sys, time
from pathlib import Path

grandchild = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
Path(sys.argv[1]).write_text(f"{os.getpid()} {grandchild.pid}")
time.sleep(30)
"""
            server = _WarmCli(server_script=f"""
import subprocess, sys, time

sys.stdin.readline()
subprocess.Popen([sys.executable, "-c", {detached!r}, {str(pids_file)!r}], start_new_session=True)
time.sleep(30)
""")
            self.addCleanup(server.close, kill=True)
            process = server._ensure()
            reply = os.dup(process.stdout.fileno())
            self.addCleanup(os.close, reply)
            command = [sys.executable, str(SCRIPT), "--version"]
            with self.assertRaises(subprocess.TimeoutExpired):
                server.run(command, command[2:], directory, dict(os.environ), timeout=.5)
            pids = [int(pid) for pid in pids_file.read_text().split()]
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(reply, selectors.EVENT_READ)
                    self.assertTrue(selector.select(1), "detached processes still hold the reply pipe")
                    self.assertEqual(os.read(reply, 1), b"")
            except AssertionError:
                for pid in pids:
                    with suppress(ProcessLookupError):
                        os.kill(pid, signal.SIGKILL)
                raise

    def test_unresponsive_warm_cli_times_out_and_reaps_worker(self):
        stalled_servers = {
            "silent": ("import sys, time\nsys.stdin.readline()\ntime.sleep(30)\n", ["--version"]),
            "mid-response": ("import sys, time\nsys.stdin.readline()\nsys.stdout.write('{\"returncode\":')\nsys.stdout.flush()\ntime.sleep(30)\n", ["--version"]),
            "blocked-write": ("import time\ntime.sleep(30)\n", ["x" * (1024 * 1024)]),
        }
        for case, (script, argv) in stalled_servers.items():
            with self.subTest(case=case):
                worker = _WarmCli(server_script=script)
                self.addCleanup(worker.close, kill=True)
                process = worker._ensure()
                command = [sys.executable, str(SCRIPT), *argv]
                started = time.monotonic()
                with self.assertRaises(subprocess.TimeoutExpired):
                    worker.run(command, argv, os.getcwd(), dict(os.environ), timeout=0.25)
                elapsed = time.monotonic() - started
                self.assertLess(elapsed, 1.5)
                self.assertIsNone(worker.process)
                self.assertIsNotNone(process.poll())
