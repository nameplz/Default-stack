import json
import time

from team_up_db import ACCOUNT_BUSY, decode, dispatch_event, dispatch_row, occupied_slots


def worker_exit_status(db, run_id):
    rows = db.execute(
        """SELECT r.* FROM codex_turn_exits r JOIN dispatches d ON d.id = r.dispatch_id
        JOIN tasks t ON t.id = d.task_id WHERE t.run_id = ? ORDER BY r.dispatch_id, r.turn""", (run_id,)
    )
    return [{"dispatch_id": row["dispatch_id"], "turn": row["turn"],
             **{key: value for key, value in json.loads(row["report"]).items() if key != "context_tag"}}
            for row in rows]


def usage_reservation(db, attempt):
    return db.execute(
        "SELECT * FROM usage_limit_reservations WHERE dispatch_id = ? AND from_turn = ?",
        (attempt["dispatch_id"], attempt["from_turn"]),
    ).fetchone()


def due_resumes(db, run):
    if not run["auto_continue"] or not slots_available(db, run):
        return []
    claude_available = slots_available(db, run, "claude")
    now = int(time.time())
    rows = db.execute(
        f"""SELECT r.dispatch_id, r.from_turn, r.next_turn, r.deadline, r.confirmed_head, t.worker,
        r.trigger, u.account_key
        FROM resume_attempts r JOIN dispatches d ON d.id = r.dispatch_id JOIN tasks t ON t.id = d.task_id
        LEFT JOIN usage_limit_reservations u USING (dispatch_id, from_turn)
        WHERE t.run_id = ? AND r.mode = 'auto' AND r.state = 'pending' AND d.phase = 'resume-pending'
        AND r.action_reason IS NULL AND r.resume_after <= ? AND ? < r.deadline
        AND (? OR t.worker != 'claude') AND NOT {ACCOUNT_BUSY}
        ORDER BY r.resume_after, r.dispatch_id""",
        (run["id"], now, now, claude_available, now),
    )
    accounts = set()
    due = []
    for row in map(dict, rows):
        account = row.pop("account_key")
        if account is not None:
            if account in accounts:
                continue
            accounts.add(account)
        else:
            row.pop("trigger")
        due.append(row)
    return due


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
        if usage_reservation(db, row):
            dispatch_event(db, dispatch, "usage-limit-action", reason="resume-window-expired")


def resume_status(db, run_id):
    rows = db.execute(
        """SELECT r.*, u.windows AS usage_windows FROM resume_attempts r
        LEFT JOIN usage_limit_reservations u USING (dispatch_id, from_turn)
        JOIN dispatches d ON d.id = r.dispatch_id
        JOIN tasks t ON t.id = d.task_id WHERE t.run_id = ? ORDER BY r.dispatch_id, r.from_turn""", (run_id,)
    )
    attempts = []
    for row in rows:
        item = decode(row, "runtime_identity")
        item.pop("claim_token")
        windows = item.pop("usage_windows")
        if windows is not None:
            item["usage_windows"] = json.loads(windows)
        attempts.append(item)
    return attempts
