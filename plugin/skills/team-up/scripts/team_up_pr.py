from contextlib import contextmanager
import fcntl
from fnmatch import fnmatchcase
import json
import os
from pathlib import Path
import subprocess
import sys

from team_up_db import (
    StateError,
    common_dir,
    dispatch_row,
    event,
    git,
    record_merge,
    repository_common_dir,
    run_row,
    task_row,
    timestamp,
    transaction,
)


PR_POLICIES = ("auto", "hold", "manual")
PR_FIX_LIMIT = 3
PR_VIEW_FIELDS = ("headRefOid,statusCheckRollup,mergeable,mergeStateStatus,autoMergeRequest,"
                  "state,mergeCommit,files,url,baseRefName,changedFiles")
PR_INFO_EVENTS = ("pr-checks-passed", "pr-behind", "pr-merged", "pr-closed", "pr-policy-downgraded")


def gh(directory, *args):
    try:
        result = subprocess.run(
            [os.environ.get("TEAM_UP_GH", "gh"), *map(str, args)],
            cwd=directory, text=True, capture_output=True, timeout=30,
        )
    except subprocess.TimeoutExpired as exc:
        raise StateError(f"gh {' '.join(map(str, args[:3]))} timed out") from exc
    if result.returncode:
        raise StateError(result.stderr.strip() or f"gh {args[0]} {args[1]} failed ({result.returncode})")
    return result.stdout


def pr_directory(db):
    if common_dir() != Path(repository_common_dir(db)):
        raise StateError("database belongs to a different repository")
    return Path(git("rev-parse", "--show-toplevel"))


def pr_view(directory, number):
    output = gh(directory, "pr", "view", number, "--json", PR_VIEW_FIELDS)
    try:
        remote = json.loads(output)
        if (remote["state"] not in ("OPEN", "MERGED", "CLOSED") or not remote["headRefOid"]
                or not isinstance(remote["statusCheckRollup"], (list, type(None)))
                or "autoMergeRequest" not in remote):
            raise ValueError
    except (ValueError, TypeError, KeyError) as exc:
        raise StateError(f"invalid GitHub state for PR #{number}") from exc
    return remote


def pr_requires_hold(directory, remote):
    try:
        lines = (directory / ".github" / "merge-policy").read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return False
    except UnicodeError as exc:
        raise StateError("could not read .github/merge-policy as UTF-8") from exc
    globs = [line for line in map(str.strip, lines) if line and not line.startswith("#")]
    if not globs:
        return False
    files = remote.get("files")
    if not isinstance(files, list) or remote.get("changedFiles", len(files)) != len(files):
        return True
    return any(
        not isinstance(file, dict) or not isinstance(file.get("path"), str) or not file["path"]
        or file.get("changeType") == "RENAMED"
        or any(path_matches(file["path"], pattern) for pattern in globs)
        for file in files
    )


def path_matches(path, pattern):
    pattern = pattern.removeprefix("./").lstrip("/")
    if pattern.endswith("/"):
        pattern += "**"
    parts = path.split("/")
    positions = {0}
    for glob in pattern.split("/"):
        if glob == "**" and positions:
            positions = set(range(min(positions), len(parts) + 1))
        else:
            positions = {i + 1 for i in positions if i < len(parts) and fnmatchcase(parts[i], glob)}
    return len(parts) in positions


def open_pr(db, task_id):
    return db.execute("SELECT * FROM pull_requests WHERE task_id = ? AND state = 'OPEN'", (task_id,)).fetchone()


@contextmanager
def pr_command_lock(db):
    database = db.execute("PRAGMA database_list").fetchone()[2]
    with open(f"{database}.pr.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise StateError("another PR command is in progress; retry after it finishes") from exc
        yield


def pr_registration(db, args):
    dispatch = dispatch_row(db, args.dispatch)
    task = task_row(db, dispatch["task_id"])
    if not dispatch["delivered"] or task["merged_commit"] is not None:
        raise StateError("pr-open requires a delivered dispatch for an unmerged task")
    old = open_pr(db, task["id"])
    if old:
        if (old["dispatch_id"], old["number"]) == (args.dispatch, args.number):
            return dispatch, old
        raise StateError(f"task {task['id']} already has open PR #{old['number']}")
    if db.execute("SELECT 1 FROM pull_requests WHERE number = ? AND state = 'OPEN'", (args.number,)).fetchone():
        raise StateError(f"PR #{args.number} already belongs to another task")
    return dispatch, None


def pr_open(db, args):
    dispatch, old = pr_registration(db, args)
    if old:
        if old["policy"] != "auto" and old["auto_merge"]:
            directory = pr_directory(db)
            remote = pr_view(directory, old["number"])
            return dict(reconcile_pr(db, run_row(db, old["run_id"]), old, directory, remote))
        return dict(old)
    directory = pr_directory(db)
    remote = pr_view(directory, args.number)
    if remote["state"] != "OPEN":
        raise StateError(f"PR #{args.number} is not open on GitHub")
    policy = "hold" if pr_requires_hold(directory, remote) else args.policy
    if policy == "auto":
        raise StateError("record the PR first, then use pr-policy auto with an approved gate")
    with transaction(db):
        dispatch, old = pr_registration(db, args)
        if old:
            return dict(old)
        now = timestamp()
        armed = remote["autoMergeRequest"] is not None
        db.execute(
            """INSERT INTO pull_requests
            (run_id, task_id, dispatch_id, number, url, policy, auto_merge, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (dispatch["run_id"], dispatch["task_id"], args.dispatch, args.number,
             args.url or remote.get("url"), policy, int(armed), now, now),
        )
        pr = open_pr(db, dispatch["task_id"])
    if armed:
        gh(directory, "pr", "merge", args.number, "--disable-auto")
        set_pr_auto_merge(db, pr, False)
    return dict(pr_by_id(db, pr["id"]))


def require_open_pr(db, task_id):
    task_row(db, task_id)
    pr = open_pr(db, task_id)
    if pr is None:
        raise StateError(f"task {task_id} has no open PR")
    return pr


def pr_by_id(db, pr_id):
    return db.execute("SELECT * FROM pull_requests WHERE id = ?", (pr_id,)).fetchone()


def require_unchanged_pr(db, pr):
    current = pr_by_id(db, pr["id"])
    if current is None or current["updated_at"] != pr["updated_at"] or dict(current) != dict(pr):
        raise StateError(f"PR #{pr['number']} changed while the command was running; retry")


def require_pr_gate(db, pr, name):
    gate = db.execute("SELECT decision FROM gates WHERE run_id = ? AND name = ?",
                      (pr["run_id"], name)).fetchone()
    if gate is None or gate["decision"] != "approve":
        raise StateError("auto policy requires --gate naming an approved gate in this run")
    if db.execute("SELECT 1 FROM task_gates WHERE run_id = ? AND name = ?",
                  (pr["run_id"], name)).fetchone():
        raise StateError(f"gate {name!r} is attached to a task; use a dedicated PR gate")
    if db.execute("SELECT 1 FROM pull_requests WHERE run_id = ? AND approval_gate = ? AND id != ?",
                  (pr["run_id"], name, pr["id"])).fetchone():
        raise StateError(f"gate {name!r} already approved another PR")
    if pr["approval_gate"] not in (None, name):
        raise StateError(f"PR #{pr['number']} already has approval gate {pr['approval_gate']!r}")


def pr_policy(db, args):
    pr = require_open_pr(db, args.task)
    gate = pr["approval_gate"]
    if args.policy == "auto":
        gate = args.gate
        require_pr_gate(db, pr, gate)
    directory = None
    if args.policy != "auto" and pr["auto_merge"]:
        directory = pr_directory(db)
        note = gh(directory, "pr", "merge", pr["number"], "--disable-auto")
        print(note.strip() or f"gh pr merge {pr['number']} --disable-auto", file=sys.stderr)
    error = None
    missed_view = False
    remote = None
    try:
        if directory is None:
            directory = pr_directory(db)
        remote = pr_view(directory, pr["number"])
    except (StateError, OSError) as exc:
        if args.policy == "auto":
            raise
        if pr["auto_merge"]:
            print(str(exc), file=sys.stderr)
            missed_view = True
        else:
            error = exc
    if args.policy == "auto":
        if remote["state"] != "OPEN" or pr_requires_hold(directory, remote):
            raise StateError(f"PR #{pr['number']} cannot use auto policy in its current GitHub state or merge policy")
    with transaction(db):
        require_unchanged_pr(db, pr)
        if args.policy == "auto":
            require_pr_gate(db, pr, gate)
        if missed_view:
            db.execute(
                """UPDATE pull_requests SET policy = ?, approval_gate = ?, auto_merge = 0, updated_at = ?
                WHERE id = ?""",
                (args.policy, gate, timestamp(), pr["id"]),
            )
        elif (args.policy, gate) != (pr["policy"], pr["approval_gate"]):
            db.execute("UPDATE pull_requests SET policy = ?, approval_gate = ?, updated_at = ? WHERE id = ?",
                       (args.policy, gate, timestamp(), pr["id"]))
        current = pr_by_id(db, pr["id"])
    if missed_view:
        return dict(current)
    if error:
        raise error
    if args.policy != "auto":
        reconcile_pr(db, run_row(db, pr["run_id"]), current, directory, remote)
    return dict(pr_by_id(db, pr["id"]))


def pr_checks(checks):
    if not checks:
        return None
    states = {check.get("conclusion") or check.get("state") or check.get("status") for check in checks}
    if states & {"ACTION_REQUIRED", "CANCELLED", "ERROR", "FAILURE", "STALE", "STARTUP_FAILURE", "TIMED_OUT"}:
        return "failing"
    return "passing" if states <= {"SUCCESS", "NEUTRAL", "SKIPPED"} else "pending"


def pr_conflict(pr):
    return pr["mergeable"] == "CONFLICTING" or pr["merge_state"] == "DIRTY"


def pr_base(run, remote, number):
    target = remote.get("baseRefName")
    base = run["base"] or target
    if target and base not in (target, f"refs/heads/{target}", f"origin/{target}", f"refs/remotes/origin/{target}"):
        raise StateError(f"PR #{number} targets {target!r}, expected {base!r}")
    return base


def observe_pr(db, run, pr, remote, requires_hold):
    state = remote["state"]
    policy = pr["policy"]
    if requires_hold:
        policy = "hold"
    sha = (remote.get("mergeCommit") or {}).get("oid") if state == "MERGED" else None
    current = {
        "state": state, "policy": policy, "head_sha": remote["headRefOid"],
        "checks": pr_checks(remote["statusCheckRollup"]), "mergeable": remote.get("mergeable"),
        "merge_state": remote.get("mergeStateStatus"), "merged_commit": sha,
        "auto_merge": int(state == "OPEN" and remote["autoMergeRequest"] is not None),
    }
    kinds = []
    if state == "MERGED":
        base = pr_base(run, remote, pr["number"])
        if not sha or not base:
            raise StateError(f"merged PR #{pr['number']} is missing its commit or base ref")
        record_merge(db, task_row(db, pr["task_id"]), base, sha)
        kinds.append("pr-merged")
    elif state == "CLOSED":
        kinds.append("pr-closed")
    else:
        new_head = current["head_sha"] != pr["head_sha"]
        checks = current["checks"]
        if new_head or checks != pr["checks"]:
            kind = {"passing": "pr-checks-passed", "failing": "pr-checks-failed"}.get(checks)
            if kind:
                kinds.append(kind)
        if pr_conflict(current) and (new_head or not pr_conflict(pr)):
            kinds.append("pr-conflict")
        if current["merge_state"] == "BEHIND" and (new_head or pr["merge_state"] != "BEHIND"):
            kinds.append("pr-behind")
        if policy != pr["policy"]:
            kinds.append("pr-policy-downgraded")
    if any(pr[key] != value for key, value in current.items()):
        fields = ", ".join(f"{key} = ?" for key in current)
        db.execute(f"UPDATE pull_requests SET {fields}, updated_at = ? WHERE id = ?",
                   (*current.values(), timestamp(), pr["id"]))
    for kind in kinds:
        event(db, run["id"], kind, {"number": pr["number"], **current}, pr["task_id"], pr["dispatch_id"])


def set_pr_auto_merge(db, pr, enabled):
    with transaction(db):
        require_unchanged_pr(db, pr)
        db.execute("UPDATE pull_requests SET auto_merge = ?, updated_at = ? WHERE id = ?",
                   (int(enabled), timestamp(), pr["id"]))


def reconcile_pr(db, run, pr, directory, remote, *, sync=False):
    requires_hold = (remote["state"] == "OPEN" and pr["policy"] == "auto"
                     and pr_requires_hold(directory, remote))
    with transaction(db):
        require_unchanged_pr(db, pr)
        observe_pr(db, run, pr, remote, requires_hold)
        current = pr_by_id(db, pr["id"])
    if current["state"] == "OPEN":
        if current["policy"] != "auto" and current["auto_merge"]:
            gh(directory, "pr", "merge", current["number"], "--disable-auto")
            set_pr_auto_merge(db, current, False)
        elif sync and current["policy"] == "auto" and current["merge_state"] == "BEHIND" and not current["auto_merge"]:
            pr_base(run, remote, current["number"])
            gh(directory, "pr", "update-branch", current["number"])
    return pr_by_id(db, pr["id"])


def pr_sync(db, args):
    run = run_row(db, args.run)
    rows = db.execute(
        "SELECT id FROM pull_requests WHERE run_id = ? AND state = 'OPEN' ORDER BY id", (args.run,),
    ).fetchall()
    synced, errors = [], []
    if rows:
        directory = pr_directory(db)
    for row in rows:
        with pr_command_lock(db):
            pr = pr_by_id(db, row["id"])
            if pr["state"] == "OPEN":
                try:
                    remote = pr_view(directory, pr["number"])
                    current = reconcile_pr(db, run, pr, directory, remote, sync=True)
                except (StateError, OSError) as exc:
                    errors.append(f"PR #{pr['number']}: {exc}")
                else:
                    synced.append(dict(current))
    if errors:
        raise StateError("\n".join(errors))
    return {"run_id": args.run, "pull_requests": synced}


def pr_arm(db, args):
    pr = require_open_pr(db, args.task)
    if pr["policy"] != "auto":
        raise StateError(f"PR #{pr['number']} policy is {pr['policy']}; pr-arm requires auto")
    directory = pr_directory(db)
    run = run_row(db, pr["run_id"])
    remote = pr_view(directory, pr["number"])
    current = reconcile_pr(db, run, pr, directory, remote)
    with transaction(db):
        require_unchanged_pr(db, current)
        if current["state"] != "OPEN":
            refusal = "is no longer open"
        elif current["policy"] != "auto":
            refusal = "is held by .github/merge-policy"
        elif current["checks"] == "failing":
            refusal = "has failing checks"
        elif pr_conflict(current):
            refusal = "has merge conflicts"
        else:
            refusal = None
            pr_base(run, remote, pr["number"])
    if refusal:
        raise StateError(f"PR #{pr['number']} {refusal}; auto-merge was not armed")
    if not current["auto_merge"]:
        gh(directory, "pr", "merge", current["number"], "--auto", "--squash",
           "--match-head-commit", current["head_sha"])
        set_pr_auto_merge(db, current, True)
    return dict(pr_by_id(db, pr["id"]))
