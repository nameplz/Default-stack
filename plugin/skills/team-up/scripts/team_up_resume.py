import json
from pathlib import Path
import secrets
import time

from team_up_codex import host_cwd, read_json, turn_directory
from team_up_db import (
    StateError, check_worktree, check_worktree_claim, decode, dispatch_event, dispatch_row, git, occupied_slots,
    run_row, task_row, timestamp,
)
from team_up_host import check_worker_session, normal_exit, worker_context


class InvalidResume(StateError):
    pass


def attempt_for_turn(db, dispatch_id, turn):
    return db.execute("SELECT * FROM resume_attempts WHERE dispatch_id = ? AND next_turn = ?",
                      (dispatch_id, turn)).fetchone()


def active_attempt(db, dispatch_id):
    return db.execute(
        """SELECT * FROM resume_attempts WHERE dispatch_id = ?
        AND state IN ('pending', 'claimed', 'authorized', 'started')""", (dispatch_id,)
    ).fetchone()


def exit_report(db, dispatch_id, turn):
    row = db.execute("SELECT report FROM codex_turn_exits WHERE dispatch_id = ? AND turn = ?",
                     (dispatch_id, turn)).fetchone()
    return json.loads(row["report"]) if row else None


def worker_exit_status(db, run_id):
    rows = db.execute(
        """SELECT r.* FROM codex_turn_exits r JOIN dispatches d ON d.id = r.dispatch_id
        JOIN tasks t ON t.id = d.task_id WHERE t.run_id = ? ORDER BY r.dispatch_id, r.turn""", (run_id,)
    )
    return [{"dispatch_id": row["dispatch_id"], "turn": row["turn"],
             **{key: value for key, value in json.loads(row["report"]).items() if key != "context_tag"}}
            for row in rows]


def check_token(attempt, token):
    if (attempt is None and token is not None or attempt is not None
            and (not token or not secrets.compare_digest((attempt["claim_token"] or "").encode(), token.encode()))):
        raise StateError("the resume token does not match this turn")


def check_placement(db, dispatch, *, check_claim=True):
    if not dispatch["worktree"] or not dispatch["branch"]:
        raise StateError("the Codex turn requires a recorded worktree and branch")
    check_worktree(db, dispatch["worktree"], dispatch["branch"], dispatch["review_main"])
    if check_claim:
        check_worktree_claim(db, dispatch["worktree"], dispatch["id"])


def placement_tag(dispatch):
    worktree = Path(dispatch["worktree"])
    git_dir = Path(git("rev-parse", "--absolute-git-dir", directory=worktree))
    return [f"{info.st_dev}:{info.st_ino}" for info in (worktree.stat(), git_dir.stat())]


def validate_source(db, dispatch, db_path, head, mode="manual"):
    if dispatch["stop_requested"] or dispatch["taken_over"] or dispatch["abandon_reason"] or dispatch["evidence"]:
        raise StateError("the dispatch has completion evidence or a cancellation")
    if dispatch["unresumable"] or not dispatch["session"]:
        raise StateError("the dispatch has no resumable session")
    worker = task_row(db, dispatch["task_id"])["worker"]
    if mode == "manual" and worker != "codex":
        raise StateError("manual same-session resume requires a Codex CLI worker")
    report = exit_report(db, dispatch["id"], dispatch["turn"])
    if not normal_exit(report, worker, dispatch["session"]):
        raise StateError("resume requires a confirmed normal exit for the saved session")
    if db.execute("""SELECT 1 FROM messages WHERE dispatch_id = ? AND turn = ?
                  AND kind = 'question' AND NOT consumed""", (dispatch["id"], dispatch["turn"])).fetchone():
        raise StateError("use the question follow-up for the outstanding question or answer")
    if db.execute("SELECT 1 FROM dispatches WHERE task_id = ? AND attempt > ?",
                  (dispatch["task_id"], dispatch["attempt"])).fetchone():
        raise StateError("a newer dispatch already exists for this task")
    if db.execute("SELECT 1 FROM pull_requests WHERE task_id = ? AND state = 'OPEN'",
                  (dispatch["task_id"],)).fetchone():
        raise StateError("reconcile the open pull request through the PR follow-up first")
    check_placement(db, dispatch)
    if placement_tag(dispatch) != report["placement_tag"]:
        raise StateError("the worktree was replaced since the previous turn")
    if git("rev-parse", "HEAD", directory=dispatch["worktree"]) != head:
        raise StateError("worktree HEAD changed since the side-effect check")
    host = read_json(Path(report["evidence_dir"]), "host.json")
    if host is None:
        raise StateError("the previous host journal is missing")
    _, home, context_tag = worker_context(worker, dispatch, host.get("options", {}))
    if report["context_tag"] != context_tag:
        raise StateError("the worker CLI, credentials, or execution settings changed")
    check_worker_session(worker, home, dispatch["session"], host_cwd(dispatch, db_path.parent))


AUTO_WINDOW = 24 * 60 * 60
AUTO_ACTIONS = ("host-approval-required", "side-effects-unconfirmed")


def reserve_auto(db, dispatch, report):
    run = run_row(db, dispatch["run_id"])
    if not run["auto_continue"]:
        return
    if db.execute("""SELECT 1 FROM resume_attempts WHERE dispatch_id = ?
                  AND mode = 'auto' AND authorized_at IS NOT NULL""", (dispatch["id"],)).fetchone():
        dispatch_event(db, dispatch, "auto-resume-limit")
        return
    now = int(time.time())
    try:
        check_placement(db, dispatch)
        if placement_tag(dispatch) != report["placement_tag"]:
            raise StateError("the worktree was replaced")
        head = git("rev-parse", "HEAD", directory=dispatch["worktree"])
    except (OSError, StateError):
        dispatch_event(db, dispatch, "auto-resume-context-changed")
        return
    db.execute(
        """INSERT INTO resume_attempts (dispatch_id, from_turn, next_turn, trigger, mode, resume_after,
        deadline, state, session, worktree, branch, confirmed_head)
        VALUES (?, ?, ?, 'normal-incomplete', 'auto', ?, ?, 'pending', ?, ?, ?, ?)""",
        (dispatch["id"], dispatch["turn"], dispatch["turn"] + 1, now, now + AUTO_WINDOW,
         dispatch["session"], dispatch["worktree"], dispatch["branch"], head),
    )
    db.execute("UPDATE dispatches SET phase = 'resume-pending' WHERE id = ?", (dispatch["id"],))
    dispatch_event(db, dispatch, "resume-reserved", next_turn=dispatch["turn"] + 1, mode="auto")


def due_resumes(db, run):
    if not run["auto_continue"] or not slots_available(db, run):
        return []
    claude_available = slots_available(db, run, "claude")
    now = int(time.time())
    return [dict(row) for row in db.execute(
        """SELECT r.dispatch_id, r.from_turn, r.next_turn, r.deadline, r.confirmed_head, t.worker
        FROM resume_attempts r JOIN dispatches d ON d.id = r.dispatch_id JOIN tasks t ON t.id = d.task_id
        WHERE t.run_id = ? AND r.mode = 'auto' AND r.state = 'pending' AND d.phase = 'resume-pending'
        AND r.action_reason IS NULL AND r.resume_after <= ? AND ? < r.deadline
        AND (? OR t.worker != 'claude') ORDER BY r.resume_after, r.dispatch_id""",
        (run["id"], now, now, claude_available),
    )]


def slots_available(db, run, worker=None):
    limit = run["claude_slots"] if worker == "claude" else run["slots"]
    return occupied_slots(db, run["id"], worker) < limit


def expired_resumes(db, run_id):
    return db.execute(
        """SELECT r.dispatch_id, r.from_turn FROM resume_attempts r
        JOIN dispatches d ON d.id = r.dispatch_id JOIN tasks t ON t.id = d.task_id
        WHERE t.run_id = ? AND r.mode = 'auto' AND r.state IN ('pending', 'claimed') AND r.deadline <= ?""",
        (run_id, int(time.time())),
    ).fetchall()


def expire_resumes(db, run_id):
    for row in expired_resumes(db, run_id):
        dispatch = dispatch_row(db, row["dispatch_id"])
        db.execute("""UPDATE resume_attempts SET state = 'expired', action_reason = 'resume-window-expired'
                   WHERE dispatch_id = ? AND from_turn = ?""", tuple(row))
        db.execute("UPDATE dispatches SET phase = 'closed' WHERE id = ?", (dispatch["id"],))
        dispatch_event(db, dispatch, "resume-expired")


def defer_auto(db, dispatch, attempt, reason):
    if not attempt or attempt["mode"] != "auto" or attempt["state"] != "pending":
        raise StateError("only a pending automatic reservation can be deferred")
    if attempt["action_reason"] != reason:
        db.execute("UPDATE resume_attempts SET action_reason = ? WHERE dispatch_id = ? AND from_turn = ?",
                   (reason, dispatch["id"], dispatch["turn"]))
        dispatch_event(db, dispatch, "resume-deferred", reason=reason)
    return {"phase": "resume-pending", "from_turn": dispatch["turn"], "next_turn": attempt["next_turn"],
            "action_reason": reason}


def reserve_or_claim(db, dispatch, args, db_path):
    attempt = active_attempt(db, dispatch["id"])
    if args.defer is not None:
        if (args.claim or args.release_token or args.host_approved or args.confirmed_head
                or args.side_effects_checked or args.replace_token or args.replace_owner):
            raise StateError("--defer must be used on its own")
        return defer_auto(db, dispatch, attempt, args.defer)
    if args.release_token is not None:
        if args.host_approved or args.confirmed_head or args.side_effects_checked or args.replace_token or args.replace_owner:
            raise StateError("--release-token cannot be combined with reservation or claim options")
        if attempt is None or attempt["state"] != "claimed" or attempt["from_turn"] != args.turn:
            raise StateError("only a claim without start authorization can be released")
        check_token(attempt, args.release_token)
        db.execute("""UPDATE resume_attempts SET state = 'pending', claim_token = NULL, claim_owner = NULL,
                   claimed_at = NULL, evidence_dir = NULL, action_reason = 'host-approval-required'
                   WHERE dispatch_id = ? AND from_turn = ?""", (dispatch["id"], args.turn))
        db.execute("UPDATE dispatches SET phase = 'resume-pending' WHERE id = ?", (dispatch["id"],))
        dispatch_event(db, dispatch, "resume-claim-released")
        return {"phase": "resume-pending", "from_turn": args.turn, "next_turn": attempt["next_turn"]}
    if args.claim is None:
        if args.replace_token or args.replace_owner or args.host_approved:
            raise StateError("claim options require --claim")
        if not args.confirmed_head or not args.side_effects_checked:
            raise StateError("verify prior side effects and provide --confirmed-head and --side-effects-checked")
        if (attempt and attempt["state"] == "pending" and attempt["from_turn"] == args.turn
                and attempt["mode"] == "manual" and attempt["confirmed_head"] == args.confirmed_head):
            return {"phase": "resume-pending", "from_turn": args.turn, "next_turn": args.turn + 1}
        if dispatch["phase"] != "closed" or dispatch["outcome"] != "incomplete":
            raise StateError("resume requires a closed, incomplete turn")
        validate_source(db, dispatch, db_path, args.confirmed_head)
        db.execute(
            """INSERT INTO resume_attempts (dispatch_id, from_turn, next_turn, trigger, mode, resume_after,
            state, session, worktree, branch, confirmed_head, action_reason)
            VALUES (?, ?, ?, 'normal-incomplete', 'manual', ?, 'pending', ?, ?, ?, ?, 'host-approval-required')""",
            (dispatch["id"], args.turn, args.turn + 1, int(time.time()), dispatch["session"],
             dispatch["worktree"], dispatch["branch"], args.confirmed_head),
        )
        db.execute("UPDATE dispatches SET phase = 'resume-pending' WHERE id = ?", (dispatch["id"],))
        dispatch_event(db, dispatch, "resume-reserved", next_turn=args.turn + 1)
        return {"phase": "resume-pending", "from_turn": args.turn, "next_turn": args.turn + 1}
    if not args.host_approved:
        raise StateError("claim requires existing host approval")
    if attempt is None or attempt["from_turn"] != args.turn or attempt["state"] not in ("pending", "claimed"):
        raise StateError("there is no unstarted resume reservation for this turn")
    worker = task_row(db, dispatch["task_id"])["worker"]
    run = run_row(db, dispatch["run_id"])
    if attempt["mode"] == "auto":
        if not args.side_effects_checked or args.confirmed_head != attempt["confirmed_head"]:
            raise StateError("verify prior side effects and provide the reserved --confirmed-head and --side-effects-checked")
    elif args.confirmed_head or args.side_effects_checked:
        raise StateError("manual claims use the previous side-effect confirmation")
    if attempt["state"] == "claimed":
        if args.replace_token is not None:
            check_token(attempt, args.replace_token)
        elif args.replace_owner != attempt["claim_owner"]:
            raise StateError("this resume is already claimed")
        if args.claim == attempt["claim_owner"]:
            raise StateError("pickup requires a new owner identity")
    elif args.replace_token or args.replace_owner:
        raise StateError("there is no previous owner to replace")
    validate_reservation(db, dispatch, attempt, db_path)
    if attempt["state"] == "pending":
        if worker == "claude" and not slots_available(db, run, "claude"):
            raise StateError("no claude slot is available for resume")
        if not slots_available(db, run):
            raise StateError("no run slot is available for resume")
    token = secrets.token_hex(32)
    path = turn_directory(db_path, dispatch["id"], attempt["next_turn"])
    db.execute("""UPDATE resume_attempts SET state = 'claimed', claim_token = ?, claim_owner = ?,
               claimed_at = ?, evidence_dir = ?, action_reason = NULL WHERE dispatch_id = ? AND from_turn = ?""",
               (token, args.claim, timestamp(), str(path), dispatch["id"], args.turn))
    db.execute("UPDATE dispatches SET phase = 'resume-starting' WHERE id = ?", (dispatch["id"],))
    dispatch_event(db, dispatch, "resume-claimed", next_turn=attempt["next_turn"], owner=args.claim)
    return {"phase": "resume-starting", "from_turn": args.turn, "next_turn": attempt["next_turn"], "token": token}


def validate_reservation(db, dispatch, attempt, db_path):
    if (dispatch["turn"], dispatch["session"], dispatch["worktree"], dispatch["branch"]) != (
        attempt["from_turn"], attempt["session"], attempt["worktree"], attempt["branch"]
    ):
        raise InvalidResume("the saved turn, session, or worktree changed")
    now = int(time.time())
    if attempt["resume_after"] > now or (attempt["deadline"] is not None and now >= attempt["deadline"]):
        raise InvalidResume("the reservation is outside its launch window")
    try:
        validate_source(db, dispatch, db_path, attempt["confirmed_head"], attempt["mode"])
    except (StateError, OSError) as exc:
        raise InvalidResume(str(exc)) from exc


def fail_unstarted_resume(db, dispatch):
    db.execute("""UPDATE resume_attempts SET state = 'failed', action_reason = 'resume-context-changed'
               WHERE dispatch_id = ? AND from_turn = ? AND state IN ('pending', 'claimed')""",
               (dispatch["id"], dispatch["turn"]))
    db.execute("UPDATE dispatches SET phase = 'closed' WHERE id = ?", (dispatch["id"],))
    dispatch_event(db, dispatch, "resume-start-failed", reason="resume-context-changed")


def cancel_resume(db, dispatch, *, takeover=False):
    attempt = active_attempt(db, dispatch["id"])
    if attempt is None:
        return False
    if attempt["authorized_at"]:
        db.execute("""UPDATE resume_attempts SET cancelled_at = coalesce(cancelled_at, ?),
                   takeover_requested_at = coalesce(takeover_requested_at, ?), action_reason = 'confirm-shutdown'
                   WHERE dispatch_id = ? AND from_turn = ?""",
                   (timestamp(), timestamp() if takeover else None, dispatch["id"], attempt["from_turn"]))
        if takeover:
            db.execute("UPDATE dispatches SET stop_requested = 1 WHERE id = ?", (dispatch["id"],))
        return False
    db.execute("""UPDATE resume_attempts SET state = 'cancelled', cancelled_at = ?, action_reason = NULL
               WHERE dispatch_id = ? AND from_turn = ?""", (timestamp(), dispatch["id"], attempt["from_turn"]))
    return True


def resume_status(db, run_id):
    rows = db.execute(
        """SELECT r.* FROM resume_attempts r JOIN dispatches d ON d.id = r.dispatch_id
        JOIN tasks t ON t.id = d.task_id WHERE t.run_id = ? ORDER BY r.dispatch_id, r.from_turn""", (run_id,)
    )
    return [{key: value for key, value in decode(row, "runtime_identity").items() if key != "claim_token"}
            for row in rows]
