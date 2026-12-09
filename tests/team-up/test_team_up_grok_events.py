import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from test_team_up_resume import SCRIPT

sys.path.insert(0, str(SCRIPT.parent))
from team_up_host import host_terminal


SESSION = "9486dfad-4bf0-48f6-810c-d7db4145453a"
CALLS = json.loads((Path(__file__).with_name("fixtures") / "grok-tool-calls.json").read_text())
SHELL = {"command": "/usr/bin/true"}
CALLS["success"].update({
    "shell-failure-output": {"shellToolCall": {"args": SHELL, "result": {"failure": {
        **SHELL, "exitCode": 1, "stdout": "Denied by permission policy: quoted text"}}}},
    "write": {"function": {"name": "write", "arguments": "{}", "result": {"success": {}}}},
    "no-result": {"otherToolCall": {"args": {}}},
})
CALLS["denied"].update({
    "grok-2.0.6-rejected": {"function": {"name": "run_terminal_command", "arguments": "{}",
                                         "result": {"error": {"rejected": True}}}},
    "shell-rejected": {"shellToolCall": {"args": SHELL, "result": {"rejected": SHELL}}},
    "shell-permission-denied": {"shellToolCall": {"args": SHELL, "result": {"permissionDenied": SHELL}}},
})


def stream(*tool_calls):
    events = [{"type": "system", "subtype": "init", "session_id": SESSION}]
    for call in tool_calls:
        events.append({"type": "tool_call", "subtype": "started", "call_id": "call-1",
                       "tool_call": {"shellToolCall": {"args": {}}}, "session_id": SESSION})
        events.append({"type": "tool_call", "subtype": "completed", "call_id": "call-1",
                       "tool_call": call, "session_id": SESSION})
    events.append({"type": "result", "subtype": "success", "is_error": False, "session_id": SESSION})
    return events


class GrokToolCallTest(unittest.TestCase):
    def terminal(self, events):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "stdout.jsonl").write_text("".join(json.dumps(event) + "\n" for event in events))
            (path / "stderr.log").write_text("")
            return host_terminal(path, "cursor", True)

    def test_completed_tool_calls_without_denial_succeed(self):
        for name, call in CALLS["success"].items():
            with self.subTest(name=name):
                self.assertEqual(self.terminal(stream(call)), (SESSION, "result.success"))

    def test_denied_tool_calls_are_approval_blocked(self):
        for name, call in CALLS["denied"].items():
            with self.subTest(name=name):
                allowed = CALLS["success"]["shell"]
                self.assertEqual(self.terminal(stream(allowed, call, allowed)), (SESSION, "approval-blocked"))

    def test_malformed_tool_call_is_invalid_output(self):
        for call in ("shellToolCall", ["shellToolCall"], None):
            with self.subTest(call=call):
                self.assertEqual(self.terminal(stream(call)), (SESSION, "invalid-output"))


if __name__ == "__main__":
    unittest.main()
