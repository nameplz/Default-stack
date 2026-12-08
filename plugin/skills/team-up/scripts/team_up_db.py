from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess


SCHEMA_VERSION = 9
DEFAULT_CLAUDE_SLOTS = 2
RUN_NOTES_LIMIT = 4096
RUN_NOTES_TRUNCATED = b"\n[Run notes truncated]"
PROGRESS_TEXT_LIMIT = 200
STALL_SECONDS = 1800
ACTIVE_WORKERS = ("claude", "codex", "cursor", "agy")
WAKE_EVENTS = ("question", "done", "pr-checks-failed", "pr-conflict", "usage-limit-action")
PR_POLICIES = ("auto", "hold", "manual")
PR_INFO_EVENTS = ("pr-checks-passed", "pr-behind", "pr-merged", "pr-closed", "pr-policy-downgraded")
AUTO_ACTIONS = ("host-approval-required", "side-effects-unconfirmed")
ADAPTERS = {
    "codex": "codex-exec-json-v1",
    "claude": "claude-stream-json-v1",
    "cursor": "grok-stream-json-v1",
    "agy": "agy-stream-json-v1",
}
TASKS_SCHEMA = """CREATE TABLE {} (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    worker TEXT NOT NULL CHECK (worker IN ('claude', 'codex', 'cursor', 'agy')),
    goal TEXT NOT NULL,
    scope TEXT NOT NULL,
    evidence_requirement TEXT NOT NULL,
    completed_at TEXT,
    merged_base TEXT,
    merged_commit TEXT
)"""
DISPATCHES_SCHEMA = """CREATE TABLE {table} (
    id INTEGER PRIMARY KEY,
    task_id INTEGER NOT NULL REFERENCES tasks(id),
    attempt INTEGER NOT NULL,
    retry_of INTEGER REFERENCES dispatches(id),
    phase TEXT NOT NULL CHECK (phase IN ('reserved', 'running', 'turn-ended', 'waiting', 'resume-pending', 'resume-starting', 'closed')),
    turn INTEGER NOT NULL DEFAULT 0,
    runtime TEXT,
    session TEXT,
    worktree TEXT,
    branch TEXT,
    review_main INTEGER NOT NULL DEFAULT 0,
    unresumable INTEGER NOT NULL DEFAULT 0,
    reserved_at TEXT NOT NULL,
    heartbeat_at TEXT,
    turn_ended_at TEXT,
    exited_at TEXT,
    exit_code INTEGER,
    outcome TEXT,
    stop_requested INTEGER NOT NULL DEFAULT 0,
    abandon_reason TEXT,
    evidence TEXT,
    keep_open INTEGER NOT NULL DEFAULT 0,
    taken_over INTEGER NOT NULL DEFAULT 0,
    delivered INTEGER NOT NULL DEFAULT 0,
{progress}    UNIQUE (task_id, attempt)
)"""
SCHEMA = f"""
CREATE TABLE repository (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    common_dir TEXT NOT NULL
);
CREATE TABLE runs (
    id INTEGER PRIMARY KEY,
    goal TEXT NOT NULL,
    slots INTEGER NOT NULL CHECK (slots > 0),
    base TEXT,
    cursor INTEGER NOT NULL DEFAULT 0
);
{TASKS_SCHEMA.format("tasks")};
CREATE INDEX tasks_run ON tasks(run_id);
CREATE TABLE dependencies (
    task_id INTEGER NOT NULL REFERENCES tasks(id),
    prerequisite_id INTEGER NOT NULL REFERENCES tasks(id),
    condition TEXT NOT NULL CHECK (condition IN ('finish', 'merge')),
    PRIMARY KEY (task_id, prerequisite_id),
    CHECK (prerequisite_id < task_id)
);
CREATE TABLE gates (
    run_id INTEGER NOT NULL REFERENCES runs(id),
    name TEXT NOT NULL,
    decision TEXT CHECK (decision IN ('approve', 'reject')),
    note TEXT,
    PRIMARY KEY (run_id, name)
);
CREATE TABLE task_gates (
    run_id INTEGER NOT NULL,
    task_id INTEGER NOT NULL REFERENCES tasks(id),
    name TEXT NOT NULL,
    PRIMARY KEY (task_id, name),
    FOREIGN KEY (run_id, name) REFERENCES gates(run_id, name)
);
{DISPATCHES_SCHEMA.format(table="dispatches", progress="")};
CREATE UNIQUE INDEX one_open_task ON dispatches(task_id) WHERE phase != 'closed';
CREATE UNIQUE INDEX one_open_worktree ON dispatches(worktree) WHERE phase != 'closed';
CREATE INDEX worktree_history ON dispatches(worktree);
CREATE TABLE messages (
    id INTEGER PRIMARY KEY,
    dispatch_id INTEGER NOT NULL REFERENCES dispatches(id),
    turn INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('question', 'instruction')),
    text TEXT NOT NULL,
    answer TEXT,
    consumed INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX messages_dispatch ON messages(dispatch_id, turn);
CREATE TABLE events (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    task_id INTEGER REFERENCES tasks(id),
    dispatch_id INTEGER REFERENCES dispatches(id),
    kind TEXT NOT NULL,
    at TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX events_run ON events(run_id, id);
"""
V5_SCHEMA = """
ALTER TABLE runs ADD COLUMN notes_version INTEGER NOT NULL DEFAULT 0;
ALTER TABLE dispatches ADD COLUMN notes_version INTEGER;
ALTER TABLE dispatches ADD COLUMN progress_text TEXT;
ALTER TABLE dispatches ADD COLUMN progress_step INTEGER;
ALTER TABLE dispatches ADD COLUMN progress_total INTEGER;
ALTER TABLE dispatches ADD COLUMN progress_at TEXT;
CREATE TABLE run_notes (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    text TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX run_notes_run ON run_notes(run_id, id);
CREATE TABLE pull_requests (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    task_id INTEGER NOT NULL REFERENCES tasks(id),
    dispatch_id INTEGER NOT NULL REFERENCES dispatches(id),
    number INTEGER NOT NULL CHECK (number > 0),
    url TEXT,
    policy TEXT NOT NULL CHECK (policy IN ('auto', 'hold', 'manual')),
    approval_gate TEXT,
    state TEXT NOT NULL DEFAULT 'OPEN' CHECK (state IN ('OPEN', 'CLOSED', 'MERGED')),
    head_sha TEXT,
    checks TEXT CHECK (checks IN ('pending', 'passing', 'failing')),
    mergeable TEXT,
    merge_state TEXT,
    auto_merge INTEGER NOT NULL DEFAULT 0 CHECK (auto_merge IN (0, 1)),
    fix_rounds INTEGER NOT NULL DEFAULT 0 CHECK (fix_rounds BETWEEN 0 AND 3),
    merged_commit TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (run_id, approval_gate) REFERENCES gates(run_id, name)
);
CREATE UNIQUE INDEX one_open_pr_per_task ON pull_requests(task_id) WHERE state = 'OPEN';
CREATE UNIQUE INDEX one_open_pr_per_number ON pull_requests(number) WHERE state = 'OPEN';
CREATE UNIQUE INDEX one_pr_per_approval_gate ON pull_requests(run_id, approval_gate) WHERE approval_gate IS NOT NULL;
"""
CLAUDE_SLOTS_COLUMN = (
    f"claude_slots INTEGER NOT NULL DEFAULT {DEFAULT_CLAUDE_SLOTS} CHECK (claude_slots IN (1, 2, 3))"
)
V7_SCHEMA = """
ALTER TABLE runs ADD COLUMN auto_continue INTEGER NOT NULL DEFAULT 0 CHECK (auto_continue IN (0, 1));
CREATE TABLE codex_turn_exits (
    dispatch_id INTEGER NOT NULL REFERENCES dispatches(id),
    turn INTEGER NOT NULL CHECK (turn > 0),
    report TEXT NOT NULL,
    PRIMARY KEY (dispatch_id, turn)
);
CREATE TABLE resume_attempts (
    dispatch_id INTEGER NOT NULL REFERENCES dispatches(id),
    from_turn INTEGER NOT NULL CHECK (from_turn > 0),
    next_turn INTEGER NOT NULL CHECK (next_turn = from_turn + 1),
    trigger TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('manual', 'auto')),
    resume_after INTEGER NOT NULL,
    deadline INTEGER CHECK (deadline >= resume_after),
    state TEXT NOT NULL CHECK (state IN ('pending', 'claimed', 'authorized', 'started',
                                        'cancelled', 'expired', 'failed', 'exited')),
    session TEXT NOT NULL,
    worktree TEXT NOT NULL,
    branch TEXT NOT NULL,
    confirmed_head TEXT NOT NULL,
    claim_token TEXT,
    claim_owner TEXT,
    claimed_at TEXT,
    authorized_at TEXT,
    runtime_identity TEXT,
    evidence_dir TEXT,
    action_reason TEXT,
    cancelled_at TEXT,
    takeover_requested_at TEXT,
    exited_at TEXT,
    PRIMARY KEY (dispatch_id, from_turn),
    CHECK (state NOT IN ('claimed', 'authorized', 'started') OR claim_token IS NOT NULL),
    CHECK (state NOT IN ('authorized', 'started', 'exited') OR authorized_at IS NOT NULL),
    CHECK (state != 'started' OR runtime_identity IS NOT NULL)
);
CREATE UNIQUE INDEX one_active_resume ON resume_attempts(dispatch_id)
WHERE state IN ('pending', 'claimed', 'authorized', 'started');
CREATE INDEX resume_due ON resume_attempts(resume_after) WHERE state = 'pending';
"""
V8_SCHEMA = """
CREATE TABLE usage_limit_reservations (
    dispatch_id INTEGER NOT NULL,
    from_turn INTEGER NOT NULL,
    account_key TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    bucket TEXT NOT NULL,
    version TEXT NOT NULL,
    signal TEXT NOT NULL,
    windows TEXT NOT NULL,
    PRIMARY KEY (dispatch_id, from_turn),
    FOREIGN KEY (dispatch_id, from_turn) REFERENCES resume_attempts(dispatch_id, from_turn)
);
CREATE INDEX usage_limit_account ON usage_limit_reservations(account_key);
"""
V9_SCHEMA = """
ALTER TABLE tasks ADD COLUMN model TEXT;
ALTER TABLE tasks ADD COLUMN effort TEXT;
"""


class StateError(Exception):
    pass


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def git(*args, directory=None, nul=False):
    result = subprocess.run(
        ["git", *args], cwd=directory, text=not nul, capture_output=True, check=False
    )
    if result.returncode:
        raise StateError(os.fsdecode(result.stderr).strip() or f"git {args[0]} failed ({result.returncode})")
    return os.fsdecode(result.stdout) if nul else result.stdout.rstrip("\n")


def common_dir(directory=None):
    return Path(git("rev-parse", "--path-format=absolute", "--git-common-dir", directory=directory)).resolve()


def database_path(args, repo_common_dir=None):
    override = args.db or os.environ.get("TEAM_UP_DB")
    if override:
        return Path(override).expanduser().resolve()
    repo_id = hashlib.sha256(os.fsencode(repo_common_dir or common_dir())).hexdigest()[:16]
    return Path.home() / ".local/state/default-stack/team-up" / f"{repo_id}.db"


def wal_reset_warning():
    version = tuple(map(int, sqlite3.sqlite_version.split(".")))
    fixed_backport = ((version[:2] == (3, 44) and version >= (3, 44, 6))
                      or (version[:2] == (3, 50) and version >= (3, 50, 7)))
    if (3, 7, 0) <= version <= (3, 51, 2) and not fixed_backport:
        return f"SQLite {sqlite3.sqlite_version} is affected by the WAL-reset bug. Use a Python build with the fix."
    return None


def repository_common_dir(db):
    row = db.execute("SELECT common_dir FROM repository WHERE id = 1").fetchone()
    if row is None:
        raise StateError("database is missing its repository identity")
    return row[0]


def rebuild_tasks(db):
    schema_objects = db.execute(
        "SELECT sql FROM sqlite_master WHERE tbl_name='tasks' "
        "AND type IN ('index', 'trigger') AND sql IS NOT NULL"
    ).fetchall()
    db.execute(TASKS_SCHEMA.format("new_tasks"))
    db.execute("""
        INSERT INTO new_tasks
        SELECT id, run_id, worker, goal, scope, evidence_requirement,
               completed_at, merged_base, merged_commit
        FROM tasks
    """)
    db.execute("DROP TABLE tasks")
    db.execute("ALTER TABLE new_tasks RENAME TO tasks")
    for row in schema_objects:
        db.execute(row["sql"])


def rebuild_dispatches(db):
    schema_objects = db.execute(
        "SELECT sql FROM sqlite_master WHERE tbl_name='dispatches' "
        "AND type IN ('index', 'trigger') AND sql IS NOT NULL"
    ).fetchall()
    columns = ", ".join(row["name"] for row in db.execute("PRAGMA table_info(dispatches)"))
    db.execute(DISPATCHES_SCHEMA.format(table="new_dispatches", progress="""    notes_version INTEGER,
    progress_text TEXT,
    progress_step INTEGER,
    progress_total INTEGER,
    progress_at TEXT,
"""))
    db.execute(f"INSERT INTO new_dispatches ({columns}) SELECT {columns} FROM dispatches")
    db.execute("DROP TABLE dispatches")
    db.execute("ALTER TABLE new_dispatches RENAME TO dispatches")
    for row in schema_objects:
        db.execute(row["sql"])


def initialize(db, repo_common_dir):
    db.execute("PRAGMA foreign_keys=OFF")
    try:
        with transaction(db):
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                if db.execute("SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchone():
                    raise StateError("refusing to initialize an existing database with unknown objects")
                for statement in SCHEMA.split(";"):
                    if statement.strip():
                        db.execute(statement)
                db.execute("INSERT INTO repository(id, common_dir) VALUES (1, ?)", (str(repo_common_dir),))
            elif version not in (3, 4, 5, 6, 7, 8, SCHEMA_VERSION):
                raise StateError(f"database schema version {version} does not match {SCHEMA_VERSION}; "
                                 "keep the existing DB and run init with a new --db path")
            elif repository_common_dir(db) != str(repo_common_dir):
                raise StateError("database belongs to a different repository")
            if version == SCHEMA_VERSION:
                return
            if version == 6 and db.execute(
                "SELECT 1 FROM dispatches WHERE phase IN ('running', 'turn-ended') LIMIT 1"
            ).fetchone():
                raise StateError("reconcile active v6 workers before upgrading this database")
            if 0 < version < 6:
                rebuild_tasks(db)
            if version < 5:
                for statement in V5_SCHEMA.split(";"):
                    if statement.strip():
                        db.execute(statement)
            if version < 6:
                db.execute(f"ALTER TABLE runs ADD COLUMN {CLAUDE_SLOTS_COLUMN}")
            if 0 < version < 7:
                rebuild_dispatches(db)
            schemas = ""
            if version < 7:
                schemas += V7_SCHEMA
            if version < 8:
                schemas += V8_SCHEMA
            schemas += V9_SCHEMA
            for statement in schemas.split(";"):
                if statement.strip():
                    db.execute(statement)
            violation = db.execute("PRAGMA foreign_key_check").fetchone()
            if violation is not None:
                raise StateError(f"cannot initialize schema version {version}: foreign key check failed "
                                 f"for {violation['table']} row {violation['rowid']}")
            db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    finally:
        db.execute("PRAGMA foreign_keys=ON")


def connect(path, repo_common_dir=None):
    create = repo_common_dir is not None
    if create:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_CREAT | os.O_RDWR, mode=0o600)
        os.close(descriptor)
    elif not path.is_file():
        raise StateError(f"database does not exist: {path}; run init first")
    db = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, isolation_level=None)
    try:
        db.execute("PRAGMA busy_timeout=5000")
        db.execute("PRAGMA foreign_keys=ON")
        db.row_factory = sqlite3.Row
        if create:
            initialize(db, repo_common_dir)
            if db.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
                if db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
                    raise StateError("could not enable SQLite WAL mode")
        else:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version in (3, 4, 5, 6, 7, 8):
                raise StateError(f"database schema version {version} at {path}; "
                                 "v3~v8 DB는 기존 절대 경로에 `init`을 한 번 실행해 v9로 이관한다.")
            if version != SCHEMA_VERSION:
                raise StateError(f"database schema version {version} does not match {SCHEMA_VERSION}; "
                                 "keep the existing DB and run init with a new --db path")
    except BaseException:
        db.close()
        raise
    return db


@contextmanager
def transaction(db, write=True):
    db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def run_row(db, run_id):
    row = db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        raise StateError(f"unknown run {run_id}")
    return row


def task_row(db, task_id):
    row = db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if row is None:
        raise StateError(f"unknown task {task_id}")
    return row


def dispatch_row(db, dispatch_id):
    row = db.execute(
        """SELECT d.*, t.run_id FROM dispatches d JOIN tasks t ON t.id = d.task_id
        WHERE d.id = ?""", (dispatch_id,)
    ).fetchone()
    if row is None:
        raise StateError(f"unknown dispatch {dispatch_id}")
    return row


def decode(row, field):
    result = dict(row)
    if result[field] is not None:
        result[field] = json.loads(result[field])
    return result


def event(db, run_id, kind, data, task_id=None, dispatch_id=None):
    db.execute(
        "INSERT INTO events(run_id, task_id, dispatch_id, kind, at, data) VALUES (?, ?, ?, ?, ?, ?)",
        (run_id, task_id, dispatch_id, kind, timestamp(), json.dumps(data, ensure_ascii=False)),
    )


def dispatch_event(db, dispatch, kind, **data):
    event(db, dispatch["run_id"], kind, {"turn": dispatch["turn"], **data},
          task_id=dispatch["task_id"], dispatch_id=dispatch["id"])


def brief(db, dispatch_id):
    dispatch = dispatch_row(db, dispatch_id)
    result = decode(dispatch, "evidence")
    result["task"] = dict(task_row(db, dispatch["task_id"]))
    result["messages"] = [dict(row) for row in db.execute(
        "SELECT * FROM messages WHERE dispatch_id = ? ORDER BY id", (dispatch_id,)
    )]
    return result


def record_merge(db, task, base, sha):
    if task["merged_commit"] is not None:
        if task["merged_commit"] != sha or task["merged_base"] != base:
            raise StateError("the task already has a recorded merge")
        return dict(task)
    db.execute("UPDATE tasks SET merged_base = ?, merged_commit = ? WHERE id = ?", (base, sha, task["id"]))
    event(db, task["run_id"], "task-merged", {"base": base, "commit": sha}, task_id=task["id"])
    return dict(task_row(db, task["id"]))


def occupied_slots(db, run_id, worker=None):
    return db.execute(
        """SELECT count(*) FROM dispatches d JOIN tasks t ON t.id = d.task_id
        WHERE t.run_id = ? AND d.phase NOT IN ('closed', 'resume-pending') AND (? IS NULL OR t.worker = ?)""",
        (run_id, worker, worker),
    ).fetchone()[0]


ACCOUNT_BUSY = """
    EXISTS (SELECT 1 FROM usage_limit_reservations other
    JOIN resume_attempts held USING (dispatch_id, from_turn)
    WHERE other.account_key = u.account_key AND other.dispatch_id != u.dispatch_id
    AND (held.state IN ('authorized', 'started') OR (held.state = 'claimed' AND held.deadline > ?)))
"""


def usage_account_busy(db, dispatch_id, from_turn, now):
    return db.execute(
        f"""SELECT 1 FROM usage_limit_reservations u WHERE u.dispatch_id = ? AND u.from_turn = ?
        AND {ACCOUNT_BUSY}""",
        (dispatch_id, from_turn, now),
    ).fetchone() is not None


def worktrees(db, *, primary=False):
    records = git("--git-dir", repository_common_dir(db), "worktree", "list", "--porcelain", "-z").split("\0\0")
    worktrees = {}
    for record in records[:1] if primary else records[1:]:
        values = dict(line.split(" ", 1) for line in record.split("\0") if " " in line)
        if "worktree" in values:
            ref = values.get("branch", "")
            if ref.startswith("refs/heads/"):
                worktrees[str(Path(values["worktree"]).resolve())] = ref[len("refs/heads/"):]
    return worktrees


def check_worktree(db, path, branch, review_main=False):
    if not Path(path).is_dir() or worktrees(db, primary=review_main).get(path) != branch:
        placement = "the primary checkout" if review_main else "a linked worktree"
        raise StateError(f"expected {placement} at {path!r} on branch {branch!r}")


def check_worktree_claim(db, path, dispatch_id=None):
    conflict = db.execute(
        """SELECT d.id FROM dispatches d WHERE d.worktree = ? AND d.id IS NOT ?
        AND (d.phase != 'closed' OR d.keep_open OR d.taken_over OR (d.evidence IS NOT NULL AND NOT d.delivered)
             OR (d.evidence IS NOT NULL AND d.abandon_reason IS NULL AND EXISTS (
                 SELECT 1 FROM messages m WHERE m.dispatch_id = d.id AND m.kind = 'instruction' AND NOT m.consumed
             )))""",
        (path, dispatch_id),
    ).fetchone()
    if conflict:
        raise StateError(f"worktree is still held by dispatch {conflict['id']}")
