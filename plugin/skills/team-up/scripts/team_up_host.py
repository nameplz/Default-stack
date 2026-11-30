import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import uuid

from team_up_codex import check_session, codex_command, host_context, host_cwd, read_terminal
from team_up_db import StateError
from team_up_limits import CLAUDE_LIMIT, CODEX_LIMIT, CURSOR_LIMIT, action_required


ADAPTERS = {
    "codex": "codex-exec-json-v1",
    "claude": "claude-stream-json-v1",
    "cursor": "cursor-stream-json-v1",
}
SUCCESS = {"codex": "turn.completed", "claude": "result.success", "cursor": "result.success"}
STDERR_DENIAL = re.compile(
    r"^(?:error:\s*)?(?:permission denied|approval (?:required|denied)|user rejected)", re.I,
)
STDERR_FAILURE = re.compile(r"^(?:error|fatal|ActionRequiredError)\s*:", re.I)
STDERR_LIMIT = {"codex": CODEX_LIMIT, "claude": CLAUDE_LIMIT, "cursor": CURSOR_LIMIT}


def worker_context(worker, dispatch, options):
    if worker == "codex":
        return host_context()
    name = "claude" if worker == "claude" else "agent"
    executable = shutil.which(name)
    if executable is None:
        raise StateError(f"{name} CLI is not on the host PATH")
    binary = Path(executable).resolve()
    checkout = Path(dispatch["worktree"])
    if worker == "claude":
        home = Path(os.environ.get("CLAUDE_CONFIG_DIR", str(Path.home() / ".claude"))).resolve()
        files = (home / "settings.json", home / ".credentials.json", checkout / ".claude/settings.json",
                 checkout / ".claude/settings.local.json")
        if options.get("settings"):
            files += (Path(options["settings"]),)
        keys = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_BASE_URL")
    else:
        home = Path.home() / ".cursor"
        files = (checkout / ".cursor/cli.json",)
        keys = ("CURSOR_API_KEY", "CURSOR_API_ENDPOINT", "XDG_CONFIG_HOME", "XDG_DATA_HOME")
    info = binary.stat()
    digest = hashlib.sha256(os.fsencode(f"{os.getuid()}:{home}:{binary}:{info.st_ino}:{info.st_ctime_ns}"))
    for file in files:
        digest.update(os.fsencode(file) + b"\0")
        if file.is_file():
            digest.update(hashlib.sha256(file.read_bytes()).digest())
    if worker == "cursor":
        config = home / "cli-config.json"
        try:
            settings = json.loads(config.read_text(encoding="utf-8")) if config.is_file() else {}
            policy = {key: settings.get(key) for key in (
                "approvalMode", "authInfo", "autoAcceptWebSearch", "model", "modelParameters",
                "network", "permissions", "sandbox", "selectedModel",
            )}
        except (ValueError, AttributeError) as exc:
            raise StateError("could not read the Cursor execution settings") from exc
        digest.update(json.dumps(policy, sort_keys=True).encode())
    digest.update(json.dumps(options, sort_keys=True).encode())
    for key in keys:
        digest.update(os.fsencode(os.environ.get(key, "") + "\0"))
    return binary, home, digest.hexdigest()


def check_worker_session(worker, home, session, directory):
    if worker == "codex":
        check_session(home, session, directory)
        return
    workspace = re.sub(r"[^A-Za-z0-9-]", "-", str(directory))
    if worker == "claude":
        storage = home / "projects" / workspace / f"{session}.jsonl"
    else:
        storage = home / "projects" / workspace.lstrip("-") / "agent-transcripts" / session / f"{session}.jsonl"
    if not storage.is_file():
        raise StateError(f"the saved {worker} session is missing for this checkout")


def worker_command(worker, binary, dispatch, state_dir, git_dir, session, options):
    if worker == "codex":
        return codex_command(binary, dispatch, state_dir, git_dir, session)
    if dispatch["review_main"]:
        raise StateError("use the existing review-main launcher for this worker")
    if worker == "cursor":
        command = [str(binary), "-p", "--trust", "--workspace", dispatch["worktree"],
                   "--output-format", "stream-json"]
    else:
        command = [str(binary), "-p", "--verbose", "--output-format", "stream-json"]
        if options.get("settings"):
            command += ["--settings", options["settings"]]
        for key, flag in (("allow", "--allowedTools"), ("deny", "--disallowedTools")):
            for tool in options.get(key, ()):
                command += [f"{flag}={tool}"]
    if session is not None:
        command += ["--resume", session]
    return command


def cursor_rejected(event):
    kind = event["type"]
    if kind == "interaction_query":
        response = event.get("result") or event.get("response")
        return isinstance(response, dict) and (
            "rejected" in response or any(isinstance(value, dict) and "rejected" in value
                                         for value in response.values())
        )
    if kind == "tool_call" and event.get("subtype") == "completed":
        return any(isinstance(call, dict) and isinstance(call.get("result"), dict)
                   and "rejected" in call["result"] for call in event["tool_call"].values())
    return False


def print_terminal(path, worker):
    session = result = None
    blocked = failed = False
    try:
        with (path / "stdout.jsonl").open(encoding="utf-8") as stream:
            for line in stream:
                if not line.endswith("\n"):
                    return session, "invalid-output"
                event = json.loads(line)
                kind = event["type"]
                if not isinstance(kind, str) or result is not None:
                    return session, "invalid-output"
                if kind == "system" and event.get("subtype") == "init":
                    if session is not None:
                        return session, "invalid-output"
                    session = str(uuid.UUID(event["session_id"]))
                elif kind == "result":
                    if session is None or event["session_id"] != session:
                        return session, "invalid-output"
                    if worker == "claude":
                        denied = event["permission_denials"]
                        if not isinstance(denied, list):
                            return session, "invalid-output"
                        blocked |= bool(denied)
                    result = event
                if session and event.get("session_id", session) != session:
                    return session, "invalid-output"
                if worker == "cursor":
                    blocked |= cursor_rejected(event)
                else:
                    blocked |= kind == "system" and event.get("subtype") == "permission_denied"
                failed |= (kind in ("error", "api_retry", "rate_limit")
                           or kind == "system" and event.get("subtype") == "api_retry"
                           or kind == "rate_limit_event" and event["rate_limit_info"]["status"] == "rejected"
                           or kind == "assistant" and bool(event.get("is_api_error_message") or event.get("error")))
    except (ValueError, UnicodeError, TypeError, KeyError, AttributeError):
        return session, "invalid-output"
    if blocked:
        return session, "approval-blocked"
    if failed:
        return session, "worker-error"
    if result is None:
        return session, "invalid-output"
    terminal = "result.success" if result.get("subtype") == "success" and result.get("is_error") is False else "result.failure"
    return session, terminal


def host_terminal(path, worker, strict):
    session, terminal = read_terminal(path, strict) if worker == "codex" else print_terminal(path, worker)
    if strict and terminal != "approval-blocked":
        with (path / "stderr.log").open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                diagnostic = line.strip()
                if STDERR_DENIAL.match(diagnostic):
                    return session, "approval-blocked"
                if terminal == SUCCESS[worker] and (
                    STDERR_FAILURE.match(diagnostic) or STDERR_LIMIT[worker].match(diagnostic)
                    or action_required(diagnostic)
                ):
                    terminal = "worker-error"
    return session, terminal


def normal_exit(report, worker, session):
    return (report and report["adapter"] == ADAPTERS.get(worker) and report["created"]
            and report["streams_eof"] and report["code"] == 0 and report["terminal"] == SUCCESS[worker]
            and bool(session) and report["session"] == session)
