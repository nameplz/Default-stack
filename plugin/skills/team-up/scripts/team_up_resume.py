import json
from pathlib import Path
import secrets
import time

from team_up_codex import check_session, host_context, host_cwd, turn_directory
from team_up_db import (
    StateError, check_worktree, check_worktree_claim, decode, dispatch_event, git, occupied_slots,
    run_row, task_row, timestamp,
)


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


def codex_exit_status(db, run_id):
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


def validate_source(db, dispatch, db_path, head):
    if dispatch["stop_requested"] or dispatch["taken_over"] or dispatch["abandon_reason"] or dispatch["evidence"]:
        raise StateError("the dispatch has completion evidence or a cancellation")
    if dispatch["unresumable"] or not dispatch["session"]:
        raise StateError("the dispatch has no resumable session")
    if task_row(db, dispatch["task_id"])["worker"] != "codex":
        raise StateError("manual same-session resume requires a Codex CLI worker")
    report = exit_report(db, dispatch["id"], dispatch["turn"])
    if (not report or not report["created"] or not report["streams_eof"] or report["code"] != 0
            or report["terminal"] != "turn.completed" or report["session"] != dispatch["session"]):
        raise StateError("resume requires a confirmed normal Codex exit for the saved session")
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
    _, home, context_tag = host_context()
    if report["context_tag"] != context_tag:
        raise StateError("the Codex CLI, credential context, or account changed")
    check_session(home, dispatch["session"], host_cwd(dispatch, db_path.parent))


def reserve_or_claim(db, dispatch, args, db_path):
    attempt = active_attempt(db, dispatch["id"])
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
                and attempt["confirmed_head"] == args.confirmed_head):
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
    if args.confirmed_head or args.side_effects_checked or not args.host_approved:
        raise StateError("claim requires existing host approval and a separate resume reservation")
    if attempt is None or attempt["from_turn"] != args.turn or attempt["state"] not in ("pending", "claimed"):
        raise StateError("there is no unstarted resume reservation for this turn")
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
    if attempt["state"] == "pending" and occupied_slots(db, dispatch["run_id"]) >= run_row(
        db, dispatch["run_id"]
    )["slots"]:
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
        validate_source(db, dispatch, db_path, attempt["confirmed_head"])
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
