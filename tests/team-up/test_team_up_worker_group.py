from contextlib import suppress
import json
import os
from pathlib import Path
import signal
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[2] / "plugin/skills/team-up/scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
previous_dont_write_bytecode = sys.dont_write_bytecode
sys.dont_write_bytecode = True
try:
    import team_up_codex
    from team_up_db import StateError
finally:
    sys.dont_write_bytecode = previous_dont_write_bytecode


THREAD = "00000000-0000-4000-8000-000000000001"
TERMINAL_EVENTS = "\n".join(
    json.dumps(event)
    for event in (
        {"type": "thread.started", "thread_id": THREAD},
        {"type": "turn.started"},
        {"type": "turn.completed"},
    )
) + "\n"

DESCENDANT_WORKER = """
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

mode = sys.argv[1]
marker_dir = Path(sys.argv[2])
child_code = "import signal, time; "
if mode == "ignore-term":
    child_code += "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
child_code += "time.sleep(60)"

if mode == "devnull":
    child = subprocess.Popen(
        [sys.executable, "-c", child_code],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
else:
    child = subprocess.Popen(
        [sys.executable, "-c", child_code],
        stdin=subprocess.DEVNULL,
    )

(marker_dir / "child.pid").write_text(str(child.pid))
sys.stdout.write(os.environ["FIXTURE_EVENTS"])
sys.stdout.flush()

release = marker_dir / "release"
if mode == "ignore-term":
    deadline = time.monotonic() + 10
    while not release.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    (marker_dir / "worker.exiting").write_text("1")
"""


class WorkerProcessGroupTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.turn_dir = self.root / "turn"
        self.turn_dir.mkdir(mode=0o700)
        self.marker_dir = self.root / "markers"
        self.marker_dir.mkdir()
        self.db_path = self.root / "state.db"
        self.bindir = self.root / "bin"
        self.bindir.mkdir()
        ps = self.bindir / "ps"
        ps.write_text("#!/bin/sh\nprintf 'fixture-process-%s\\n' \"$2\"\n")
        ps.chmod(0o700)
        self.worker_script = self.root / "mock_worker.py"
        self.worker_script.write_text(DESCENDANT_WORKER)
        self.addCleanup(self.cleanup_process_group)

    def worker_pid(self):
        runtime = self.turn_dir / "runtime.json"
        if not runtime.exists():
            return None
        return json.loads(runtime.read_text())["pid"]

    def cleanup_process_group(self):
        pid = self.worker_pid()
        if pid is not None:
            with suppress(ProcessLookupError):
                os.killpg(pid, signal.SIGKILL)

    def patched_env(self):
        return patch.dict(
            os.environ,
            {
                "PATH": f"{self.bindir}{os.pathsep}{os.environ['PATH']}",
                "FIXTURE_EVENTS": TERMINAL_EVENTS,
            },
        )

    def test_descendant_process_group_terminated_on_normal_exit(self):
        command = [sys.executable, str(self.worker_script), "devnull", str(self.marker_dir)]
        with self.patched_env():
            team_up_codex.run_worker(
                self.turn_dir,
                command,
                self.root,
                None,
                self.db_path,
                lambda: False,
            )
        pid = self.worker_pid()
        self.assertIsNotNone(pid)
        exit_data = json.loads((self.turn_dir / "exit.json").read_text())
        self.assertEqual(exit_data["code"], 0)
        with self.assertRaises(ProcessLookupError):
            os.killpg(pid, 0)

    def test_held_stream_child_does_not_hang_run_worker(self):
        command = [sys.executable, str(self.worker_script), "held-stream", str(self.marker_dir)]
        failure = []

        def target():
            try:
                team_up_codex.run_worker(
                    self.turn_dir,
                    command,
                    self.root,
                    None,
                    self.db_path,
                    lambda: False,
                )
            except BaseException as exc:
                failure.append(exc)

        with self.patched_env():
            runner = threading.Thread(target=target, daemon=True)
            runner.start()
            runner.join(timeout=8.0)
            if runner.is_alive():
                self.cleanup_process_group()
                runner.join(timeout=5.0)
                self.fail("run_worker timed out while a descendant held stdout/stderr open")

        if failure:
            raise failure[0]
        pid = self.worker_pid()
        self.assertIsNotNone(pid)
        exit_data = json.loads((self.turn_dir / "exit.json").read_text())
        self.assertEqual(exit_data["code"], 0)
        with self.assertRaises(ProcessLookupError):
            os.killpg(pid, 0)

    def test_exception_group_cleanup_after_worker_exits(self):
        command = [sys.executable, str(self.worker_script), "ignore-term", str(self.marker_dir)]
        released = False

        def stopped():
            nonlocal released
            if not released and (self.marker_dir / "child.pid").exists():
                released = True
                (self.marker_dir / "release").write_text("1")
                deadline = time.monotonic() + 5.0
                while not (self.marker_dir / "worker.exiting").exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                time.sleep(0.1)
                raise StateError("injected failure after worker exit")
            return False

        with self.patched_env():
            with self.assertRaises(StateError):
                team_up_codex.run_worker(
                    self.turn_dir,
                    command,
                    self.root,
                    None,
                    self.db_path,
                    stopped,
                )

        pid = self.worker_pid()
        self.assertIsNotNone(pid)
        with self.assertRaises(ProcessLookupError):
            os.killpg(pid, 0)
