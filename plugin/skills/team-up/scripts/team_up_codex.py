from contextlib import contextmanager, suppress
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import stat
import subprocess
import tempfile
from threading import Thread
import time
import uuid

from team_up_db import StateError, timestamp


def require_host_approval(args):
    if not args.host_approved or os.environ.get("CODEX_SANDBOX"):
        raise StateError("run the host launcher through the approved Codex shell action")


def turn_directory(db_path, dispatch_id, turn):
    return db_path.with_name(f".{db_path.name}.turns") / f"d{dispatch_id}-t{turn}"


def private_directory(path):
    for directory in (path.parent, path):
        directory.mkdir(mode=0o700, exist_ok=True)
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise StateError("turn evidence requires an owner-only state directory")


@contextmanager
def host_lock(path):
    with (path / "host.lock").open("a") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def save_json(path, name, value):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path, delete=False) as file:
        json.dump(value, file, ensure_ascii=False)
        file.flush()
        os.fsync(file.fileno())
    os.replace(file.name, path / name)
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def read_json(path, name):
    try:
        return json.loads((path / name).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (ValueError, UnicodeError) as exc:
        raise StateError(f"invalid Codex host evidence: {name}") from exc


def host_context(options=None):
    binary = shutil.which("codex")
    if binary is None:
        raise StateError("Codex CLI is not on the host PATH")
    binary = Path(binary).resolve()
    home = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))).resolve()
    auth = home / "auth.json"
    identity_files = [binary.stat()]
    if auth.is_file():
        identity_files.append(auth.stat())
    digest = hashlib.sha256()
    digest.update(os.fsencode(f"{os.getuid()}:{home}:{binary}"))
    for info in identity_files:
        digest.update(f"{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_ctime_ns}".encode())
    for key in ("OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "OPENAI_BASE_URL"):
        digest.update(os.fsencode(os.environ.get(key, "") + "\0"))
    if options:
        digest.update(json.dumps(options, sort_keys=True).encode())
    return binary, home, digest.hexdigest()


def check_session(home, session, directory):
    try:
        if str(uuid.UUID(session)) != session:
            raise ValueError
        matches = list((home / "sessions").rglob(f"rollout-*-{session}.jsonl"))
        if len(matches) != 1:
            raise ValueError
        with matches[0].open(encoding="utf-8") as file:
            event = json.loads(file.readline())
        if (event.get("type") != "session_meta" or event["payload"]["id"] != session
                or Path(event["payload"]["cwd"]).resolve() != directory):
            raise ValueError
    except (ValueError, OSError, TypeError, AttributeError, KeyError) as exc:
        raise StateError("the saved Codex session is missing or does not belong to this checkout") from exc


def host_cwd(dispatch, state_dir):
    return state_dir if dispatch["review_main"] else Path(dispatch["worktree"])


def codex_command(binary, dispatch, state_dir, git_dir, session, options=None):
    options = options or {}
    command = [str(binary), "exec", "--ignore-user-config", "-c", 'cli_auth_credentials_store="file"']
    if options.get("model"):
        command += ["--model", options["model"]]
    if options.get("effort"):
        command += ["-c", f'model_reasoning_effort={json.dumps(options["effort"])}']
    if dispatch["review_main"]:
        checkout = Path(dispatch["worktree"])
        if any(state_dir.is_relative_to(path) or path.is_relative_to(state_dir) for path in (checkout, git_dir)):
            raise StateError("review state must be in a separate directory outside the checkout and Git metadata")
        profile = (f'permissions.team-up-review.filesystem={{":root"="read", '
                   f'{json.dumps(str(state_dir))}="write"}}')
        command += ["--ignore-rules", "--skip-git-repo-check", "-c", 'approval_policy="never"',
                    "-c", 'default_permissions="team-up-review"', "-c", profile]
    else:
        command += ["-s", "workspace-write", "--add-dir", str(state_dir), "-c", 'approval_policy="never"']
    if session is not None:
        command += ["resume", session]
    return [*command, "--json", "-"]


def resume_brief(brief, db_path, script, python, checks):
    turn = brief["turn"]
    task = brief["task"]
    instructions = [m for m in brief["messages"] if not m["consumed"] and (
        m["kind"] == "instruction" and m["turn"] < turn
        or m["kind"] == "question" and m["turn"] < turn and m["answer"] is not None
    )]
    prefix = shlex.join((python, str(script), "--db", str(db_path)))
    report = f"{brief['id']} --turn {turn}"
    directory = shlex.quote(brief["worktree"])
    git_prefix = f"git -C {directory}"
    approved = list(checks)
    if brief["review_main"]:
        approved.extend((f"{git_prefix} --no-optional-locks status --short --untracked-files=all",
                         f"{git_prefix} --no-pager diff --no-ext-diff --no-textconv --binary HEAD"))
    lines = [
        f"Run: {brief['run_id']}", f"Task: {task['id']}", f"Dispatch: {brief['id']}", f"Turn: {turn}",
        f"Worktree and branch: {brief['worktree']} ({brief['branch']})", f"Goal: {task['goal']}",
        f"Edit only: {task['scope']}", f"Evidence: {task['evidence_requirement']}",
        f"Run notes:\n{brief['notes']}", f"State DB: {db_path}", f"Python: {python}", f"Script: {script}",
        "Verify:", *approved,
        f"{prefix} progress {report} --step <k/n> '<진행>'",
        f"{prefix} record {report} '<질문>'",
        f"{prefix} done {report} --evidence-file <절대 경로>",
        "직전 턴의 확인된 결과에서 이어가세요. 이미 완료한 단계는 기록을 확인하세요.",
        "막혔다면 질문을 기록하고 턴을 끝내세요. 승인된 검사 명령은 각각 별도 셸 호출로 실행하세요.",
        "수정이 있다면 작업 범위에 대해 승인된 diff를 확인하고 완료 근거에 남기세요.",
        "스테이징, 커밋, PR 및 게시 작업은 코디네이터에게 맡기세요.",
    ]
    if brief["review_main"]:
        lines.append("파일을 수정하지 마세요. 완료 근거에 changed_code: false를 사용하세요.")
    for message in instructions:
        lines.append(message["text"])
        if message["kind"] == "question":
            lines.append(message["answer"])
    return {"prompt": "\n".join(lines) + "\n", "message_ids": [m["id"] for m in instructions]}


def read_terminal(path, strict=False):
    session = terminal = None
    turns = 0
    failed = False
    try:
        with (path / "stdout.jsonl").open(encoding="utf-8") as file:
            for line in file:
                if not line.endswith("\n"):
                    return session, "invalid-output"
                event = json.loads(line)
                kind = event["type"]
                if not isinstance(kind, str) or (kind == "error" and terminal):
                    return session, "invalid-output"
                if kind == "thread.started":
                    if session is not None or turns or terminal:
                        return None, "invalid-output"
                    session = str(uuid.UUID(event["thread_id"]))
                elif kind == "turn.started":
                    turns += 1
                elif kind in ("turn.completed", "turn.failed"):
                    if not session or turns != 1 or terminal:
                        return session, "invalid-output"
                    terminal = kind
                elif kind == "error":
                    failed = True
                elif kind in ("approval.required", "permission.denied"):
                    return session, "approval-blocked"
    except (ValueError, UnicodeError, TypeError, KeyError):
        return session, "invalid-output"
    if strict and failed and terminal == "turn.completed":
        return session, "worker-error"
    return session, terminal if terminal and turns == 1 else "invalid-output"


def process_identity(process):
    started = subprocess.run(["ps", "-p", str(process.pid), "-o", "lstart="],
                             capture_output=True, text=True, check=False).stdout.strip()
    if not started:
        raise StateError("could not record the worker process start identity")
    return {"pid": process.pid, "started": started}


def drain(stream, target, errors):
    try:
        with stream, target.open("xb") as file:
            shutil.copyfileobj(stream, file)
            file.flush()
            os.fsync(file.fileno())
    except OSError as exc:
        errors.append(exc)


def group_alive(pgid):
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    return True


def terminate_process_group(worker, stop_time=None, grace=3.0, poll_interval=0.05):
    worker.poll()
    if not group_alive(worker.pid):
        return
    if stop_time is None:
        with suppress(ProcessLookupError):
            os.killpg(worker.pid, signal.SIGTERM)
        stop_time = time.monotonic()
    while True:
        worker.poll()
        if not group_alive(worker.pid):
            return
        if time.monotonic() - stop_time >= grace:
            with suppress(ProcessLookupError):
                os.killpg(worker.pid, signal.SIGKILL)
        time.sleep(poll_interval)


def run_worker(path, command, cwd, prompt, db_path, stopped, terminal_reader=read_terminal):
    save_json(path, "launching.json", {"at": timestamp()})
    env = dict(os.environ, TEAM_UP_DB=str(db_path))
    with tempfile.TemporaryFile(dir=path) as stdin:
        if prompt is not None:
            stdin.write(prompt.encode("utf-8"))
            stdin.seek(0)
        try:
            worker = subprocess.Popen(command, cwd=cwd, env=env,
                                      stdin=stdin if prompt is not None else subprocess.DEVNULL, start_new_session=True,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError:
            save_json(path, "exit.json", {"created": False, "observed_at": timestamp()})
            return
        errors = []
        streams = (("stdout.jsonl", worker.stdout), ("stderr.log", worker.stderr))
        readers = [Thread(target=drain, args=(stream, path / name, errors), daemon=True)
                   for name, stream in streams]
        for reader in readers:
            reader.start()
        stop_time = None
        try:
            identity = process_identity(worker)
            save_json(path, "runtime.json", identity)
            while worker.poll() is None:
                if stopped():
                    if stop_time is None:
                        with suppress(ProcessLookupError):
                            os.killpg(worker.pid, signal.SIGTERM)
                        stop_time = time.monotonic()
                    elif time.monotonic() - stop_time >= 3:
                        with suppress(ProcessLookupError):
                            os.killpg(worker.pid, signal.SIGKILL)
                time.sleep(0.05)
            terminate_process_group(worker, stop_time=stop_time)
            for reader in readers:
                reader.join()
            if errors:
                raise errors[0]
        except (KeyboardInterrupt, OSError, StateError):
            terminate_process_group(worker, stop_time=stop_time)
            raise
    session, terminal = terminal_reader(path)
    save_json(path, "exit.json", {"created": True, "code": worker.returncode, "streams_eof": True,
                                 "identity": identity, "session": session, "terminal": terminal,
                                 "observed_at": timestamp()})
