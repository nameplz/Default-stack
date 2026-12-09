from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
from urllib.parse import quote
import uuid

from team_up_codex import check_session, codex_command, host_context, host_cwd, read_terminal
from team_up_db import ADAPTERS, StateError, git
from team_up_limits import CLAUDE_LIMIT, CODEX_LIMIT, action_required


SUCCESS = {"codex": "turn.completed", "claude": "result.success", "cursor": "result.success",
           "agy": "result.success"}
STDERR_DENIAL = re.compile(
    r"^(?:error:\s*)?(?:permission denied|approval (?:required|denied)|user rejected)", re.I,
)
GROK_DENIAL = re.compile(r"Denied by permission policy|^No one can approve this action")
STDERR_FAILURE = re.compile(r"^(?:error|fatal|ActionRequiredError)\s*:", re.I)
STDERR_LIMIT = {"codex": CODEX_LIMIT, "claude": CLAUDE_LIMIT}
POLICY_SETTINGS = {
    "agy": ("antigravity-cli/settings.json", "agy", (
        "agentMode", "allowNonWorkspaceAccess", "contextWindow", "customModelsConfig",
        "disableSlashCommands", "enableTerminalSandbox", "gcp", "model", "modelProvider",
        "orchestrator", "permissions", "sandboxProxy", "toolPermission", "useG1Credits",
    )),
}


def task_options(task, base=None):
    options = {key: value for key, value in (base or {}).items() if key not in ("model", "effort")}
    if task["model"] is not None:
        options["model"] = task["model"]
    if task["effort"] is not None:
        options["effort"] = task["effort"]
    return options


def worker_context(worker, dispatch, options):
    if worker == "codex":
        return host_context(options)
    name = "grok" if worker == "cursor" else worker
    executable = shutil.which(name)
    if executable is None:
        raise StateError(f"{name} CLI is not on the host PATH")
    entrypoint = Path(executable).absolute()
    binary = entrypoint.resolve()
    checkout = Path(dispatch["worktree"])
    if worker == "claude":
        home = Path(os.environ.get("CLAUDE_CONFIG_DIR", str(Path.home() / ".claude"))).resolve()
        files = (home / "settings.json", home / ".credentials.json", checkout / ".claude/settings.json",
                 checkout / ".claude/settings.local.json")
        if options.get("settings"):
            files += (Path(options["settings"]),)
        keys = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_BASE_URL")
    elif worker == "agy":
        home = Path.home() / ".gemini"
        files = (checkout / ".gemini/settings.json",)
        keys = ("GEMINI_API_KEY", "GOOGLE_GEMINI_BASE_URL", "GOOGLE_APPLICATION_CREDENTIALS", "CLOUDSDK_CORE_PROJECT")
    else:
        home = (checkout / os.environ.get("GROK_HOME", str(Path.home() / ".grok"))).resolve()
        files = grok_settings(home, checkout)
        keys = sorted(key for key in os.environ
                      if key.startswith(("GROK_", "XAI_")) or key == "CURSOR_API_KEY")
    info = binary.stat()
    digest = hashlib.sha256(os.fsencode(f"{os.getuid()}:{home}:{binary}:{info.st_ino}:{info.st_ctime_ns}"))
    if worker == "cursor":
        digest.update(os.fsencode(entrypoint) + b"\0")
        auth = checkout / os.environ.get("GROK_AUTH_PATH", str(home / "auth.json"))
        if auth.is_file():
            info = auth.stat()
            digest.update(os.fsencode(f"{auth}:{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_ctime_ns}"))
        binary = entrypoint
    for file in files:
        digest.update(os.fsencode(file) + b"\0")
        if file.is_file():
            digest.update(hashlib.sha256(file.read_bytes()).digest())
    if worker in POLICY_SETTINGS:
        relpath, label, policy_keys = POLICY_SETTINGS[worker]
        config = home / relpath
        try:
            settings = json.loads(config.read_text(encoding="utf-8")) if config.is_file() else {}
            policy = {key: settings.get(key) for key in policy_keys}
        except (ValueError, AttributeError) as exc:
            raise StateError(f"could not read the {label} execution settings") from exc
        digest.update(json.dumps(policy, sort_keys=True).encode())
    digest.update(json.dumps(options, sort_keys=True).encode())
    for key in keys:
        if worker == "cursor":
            digest.update(os.fsencode(key) + b"=")
        digest.update(os.fsencode(os.environ.get(key, "") + "\0"))
    return binary, home, digest.hexdigest()


def grok_settings(home, checkout):
    user = Path.home()
    managed = ("requirements.toml", "managed_config.toml")
    files = [
        home / "config.toml", home / "sandbox.toml",
        checkout / ".grok/config.toml", checkout / ".grok/sandbox.toml",
    ]
    if overlay := os.environ.get("GROK_CONFIG_PATH"):
        files.append(checkout / overlay)
    for root in (user, checkout):
        files.extend(root / name for name in (".claude/settings.json", ".claude/settings.local.json",
                                              ".cursor/hooks.json"))
    for hooks in (home / "hooks", checkout / ".grok/hooks"):
        files.extend(sorted(hooks.glob("*.json")))
    files.extend(root / name for root in (home, Path("/etc/grok")) for name in managed)
    primary_record = git("worktree", "list", "--porcelain", "-z", directory=checkout, nul=True).split("\0\0", 1)[0]
    scopes = [checkout]
    if "bare" not in primary_record.split("\0"):
        primary = Path(primary_record.split("\0", 1)[0].removeprefix("worktree ")).resolve()
        if primary != checkout:
            scopes.append(primary)
            files.append(primary / ".claude/settings.local.json")
    for scope in scopes:
        grants = home / "sessions" / quote(str(scope), safe="")
        files.append(grants / "permission.toml")
        files.extend(sorted(grants.glob("permission_*.toml")))
    return files


def check_worker_session(worker, home, session, directory):
    if worker == "codex":
        check_session(home, session, directory)
        return
    if worker == "agy":
        try:
            if str(uuid.UUID(session)) != session:
                raise ValueError
        except (ValueError, TypeError, AttributeError) as exc:
            raise StateError("the saved agy conversation ID is invalid") from exc
        base = home / "antigravity-cli"
        if not any((base / "conversations" / f"{session}{ext}").is_file() for ext in (".db", ".pb")):
            raise StateError("the saved agy conversation is missing")
        summaries = base / "conversation_summaries.db"
        if summaries.is_file():
            try:
                with closing(sqlite3.connect(f"{summaries.resolve().as_uri()}?mode=ro", uri=True)) as db:
                    row = db.execute(
                        "SELECT killed, workspace_uris FROM conversation_summaries WHERE conversation_id = ?",
                        (session,),
                    ).fetchone()
            except (sqlite3.Error, OSError):
                return
            if row is not None:
                killed, raw_uris = row
                if killed:
                    raise StateError("the saved agy conversation was killed")
                try:
                    uris = json.loads(raw_uris)
                    if not isinstance(uris, list) or Path(directory).resolve().as_uri() not in uris:
                        raise ValueError
                except (ValueError, TypeError) as exc:
                    raise StateError("the saved agy conversation does not belong to this checkout") from exc
        return
    if worker == "cursor":
        try:
            if str(uuid.UUID(session)) != session:
                raise ValueError
            saved = home / "agent-host" / "sessions" / session
            metadata = json.loads((saved / "meta.json").read_bytes())
            if (metadata["sessionId"] != session or not isinstance(metadata["workspacePaths"], list)
                    or str(Path(directory).resolve()) not in metadata["workspacePaths"]
                    or not (saved / "session.sqlite").is_file()):
                raise ValueError
        except (ValueError, OSError, TypeError, AttributeError, KeyError) as exc:
            raise StateError("the saved Grok session is missing or does not belong to this checkout") from exc
        return
    workspace = re.sub(r"[^A-Za-z0-9-]", "-", str(directory))
    if not (home / "projects" / workspace / f"{session}.jsonl").is_file():
        raise StateError(f"the saved {worker} session is missing for this checkout")


def worker_command(worker, binary, dispatch, state_dir, git_dir, session, options):
    if worker == "codex":
        return codex_command(binary, dispatch, state_dir, git_dir, session, options)
    if dispatch["review_main"]:
        raise StateError("use the existing review-main launcher for this worker")
    if worker == "agy":
        settings = json.dumps({
            "toolPermission": "proceed-in-sandbox",
            "permissions": {"allow": [f"write_file({state_dir})"]},
        })
        command = [str(binary), "--sandbox", "--disable-slash-commands", "--mode", "accept-edits",
                   "--settings", settings,
                   "--output-format", "stream-json", "--print-timeout", "1800s"]
        if options.get("model"):
            command += ["--model", options["model"]]
        if options.get("effort"):
            command += ["--effort", options["effort"]]
        for directory in dict.fromkeys((state_dir, Path(__file__).resolve().parent, git_dir)):
            command += ["--add-dir", str(directory)]
        if session is not None:
            command += ["--conversation", session]
        return command
    if worker == "cursor":
        command = [str(binary), "--cwd", dispatch["worktree"], "--trust", "--permission-mode", "dontAsk",
                   "--no-memory", "--output-format", "stream-json"]
        if options.get("model"):
            command += ["--model", options["model"]]
        if options.get("effort"):
            command += ["--reasoning-effort", options["effort"]]
        if session is not None:
            command += ["--resume", session]
        return command + ["-p"]
    command = [str(binary), "-p", "--verbose", "--output-format", "stream-json"]
    if options.get("model"):
        command += ["--model", options["model"]]
    if options.get("effort"):
        command += ["--effort", options["effort"]]
    if options.get("settings"):
        command += ["--settings", options["settings"]]
    for key, flag in (("allow", "--allowedTools"), ("deny", "--disallowedTools")):
        for tool in options.get(key, ()):
            command += [f"{flag}={tool}"]
    if session is not None:
        command += ["--resume", session]
    return command


def grok_messages(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from grok_messages(item)
    elif isinstance(value, list):
        for item in value:
            yield from grok_messages(item)


def grok_denied(result):
    if not isinstance(result, dict):
        return False
    if "rejected" in result or "permissionDenied" in result:
        return True
    for error in (result.get("error"), (result.get("spawnError") or {}).get("error")):
        if isinstance(error, dict) and error.get("rejected") is True:
            return True
        if any(GROK_DENIAL.search(message) for message in grok_messages(error)):
            return True
    return False


def grok_rejected(event):
    if event["type"] != "tool_call" or event.get("subtype") != "completed":
        return False
    call = event["tool_call"]
    payloads = [call, *(value for value in call.values() if isinstance(value, dict))]
    return any(grok_denied(payload.get("result")) for payload in payloads)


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
                    if event["session_id"] != session:
                        return session, "invalid-output"
                    blocked |= grok_rejected(event)
                    failed |= kind == "retry"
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


def agy_terminal(path):
    session = result = None
    blocked = failed = False
    try:
        with (path / "stdout.jsonl").open(encoding="utf-8") as stream:
            for line in stream:
                if not line.endswith("\n") or result is not None:
                    return session, "invalid-output"
                event = json.loads(line)
                kind = event["event"]
                if kind == "init" and session is None:
                    session = str(uuid.UUID(event["conversation_id"]))
                    continue
                if kind not in ("result", "step_update") or session is None:
                    return session, "invalid-output"
                payload = event[kind]
                if payload["conversation_id"] != session:
                    return session, "invalid-output"
                if kind == "result":
                    result = payload
                    denied = result.get("denied_actions", [])
                    if not isinstance(denied, list):
                        return session, "invalid-output"
                    blocked |= bool(denied)
                elif payload["state"] == "ERROR":
                    error = payload.get("error") or (payload.get("tool_info") or {}).get("error") or {}
                    message = error.get("message", "").lower()
                    denied = any(text in message for text in ("permission check failed", "permission denied"))
                    blocked |= denied
                    if denied or payload.get("step_type") != "tool" or error.get("type") != "TOOL_ERROR":
                        failed = True
    except (ValueError, TypeError, KeyError, AttributeError):
        return session, "invalid-output"
    if blocked:
        return session, "approval-blocked"
    if result and result.get("finished_reason") == "print_timeout":
        return session, "print-timeout"
    if failed or result and result.get("status") == "ERROR":
        return session, "worker-error"
    if result and result.get("status") == "SUCCESS":
        return session, "result.success"
    return session, "invalid-output"


def host_terminal(path, worker, strict):
    if worker == "codex":
        session, terminal = read_terminal(path, strict)
    elif worker == "agy":
        session, terminal = agy_terminal(path)
    else:
        session, terminal = print_terminal(path, worker)
    if strict and terminal != "approval-blocked":
        with (path / "stderr.log").open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                diagnostic = line.strip()
                if STDERR_DENIAL.match(diagnostic):
                    return session, "approval-blocked"
                if worker == "cursor" and diagnostic.lower().startswith("permission required:"):
                    return session, "approval-blocked"
                if worker == "agy":
                    if "auto-denied" in diagnostic and "headless mode" in diagnostic:
                        return session, "approval-blocked"
                    if diagnostic.startswith("AGY_ERROR:"):
                        if terminal == "print-timeout" or "print_timeout" in diagnostic:
                            return session, "print-timeout"
                        terminal = "worker-error"
                    elif (terminal != SUCCESS[worker] and "loadCodeAssist" in diagnostic
                          and re.search(r"\b429\b", diagnostic)):
                        terminal = "worker-error"
                if terminal == SUCCESS[worker] and (
                    STDERR_FAILURE.match(diagnostic)
                    or (worker in STDERR_LIMIT and STDERR_LIMIT[worker].match(diagnostic))
                    or action_required(diagnostic)
                ):
                    terminal = "worker-error"
    return session, terminal


def normal_exit(report, worker, session):
    return (report and report["adapter"] == ADAPTERS.get(worker) and report["created"]
            and report["streams_eof"] and report["code"] == 0 and report["terminal"] == SUCCESS[worker]
            and bool(session) and report["session"] == session)
