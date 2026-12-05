from datetime import datetime, timezone
from html import escape
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import time

from team_up_db import (
    ACTIVE_WORKERS,
    STALL_SECONDS,
    StateError,
    git,
    occupied_slots,
    run_row,
    transaction,
)
from team_up_pr import PR_FIX_LIMIT, pr_conflict
from team_up_resume import worker_exit_status, due_resumes, resume_status


BOARD_GROUPS = (
    ("needs_user", "내 차례"),
    ("in_progress", "진행 중"),
    ("review", "검토 대기"),
    ("merging", "머지 중"),
    ("blocked", "막힘"),
    ("done", "완료"),
)
USAGE_ACTIONS = {
    "authentication-required": "워커 인증 확인 필요",
    "billing-required": "워커 결제·지출 한도 확인 필요",
    "credits-required": "워커 크레딧 확인 필요",
    "reset-missing": "사용 한도 리셋 시각 확인 필요",
    "reset-conflict": "사용 한도 리셋 정보 불일치",
    "reset-past": "사용 한도 리셋 시각 경과",
    "reset-too-far": "사용 한도 리셋까지 24시간 초과",
    "recheck-unavailable": "사용 한도 재확인 필요",
    "usage-context-changed": "워커 계정·제공자·모델 확인 필요",
    "usage-signal-unverified": "사용 한도 확인 후 수동 재개",
    "usage-start-limit": "사용 한도 자동 재개 횟수 소진",
    "resume-window-expired": "사용 한도 자동 재개 기한 만료",
}


def elapsed(since, now):
    seconds = max(0, int((now - datetime.fromisoformat(since)).total_seconds()))
    if seconds < 60:
        return f"{seconds}초"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}분"
    return f"{minutes // 60}시간 {minutes % 60}분"


def short_goal(goal, limit=48):
    line = goal.strip().splitlines()[0] if goal.strip() else ""
    return line if len(line) <= limit else line[:limit - 1] + "…"


def untracked_lines(path):
    if path.is_symlink():
        target = os.readlink(path)
        return target.count("\n") + (not target.endswith("\n"))
    if not path.is_file():
        return 0
    with path.open("rb") as file:
        chunk = file.read(8000)
        if not chunk or b"\0" in chunk:
            return 0
        lines = 0
        while chunk:
            lines += chunk.count(b"\n")
            last_byte = chunk[-1:]
            chunk = file.read(65536)
        return lines + (last_byte != b"\n")


def worktree_diff_stats(worktree):
    if not worktree:
        return None
    try:
        root = Path(worktree)
        if not (root / ".git").exists():
            return None
        options = {"directory": root, "nul": True}
        diff = git("--no-optional-locks", "diff", "--numstat", "-z", "--no-ext-diff",
                   "--no-textconv", "HEAD", "--", **options)
        untracked = git("--no-optional-locks", "ls-files", "--others", "--exclude-standard", "-z", **options)
        files = added = deleted = 0
        records = iter(diff.split("\0"))
        for record in records:
            if not record:
                break
            additions, deletions, path = record.split("\t", 2)
            renamed_with_old_and_new_paths_next = not path
            if renamed_with_old_and_new_paths_next:
                next(records)
                next(records)
            files += 1
            if additions != "-":
                added += int(additions)
                deleted += int(deletions)
        for path in untracked.split("\0"):
            if path:
                files += 1
                added += untracked_lines(root / path)
    except (OSError, StateError):
        return None
    return {"files": files, "added": added, "deleted": deleted}


def board_pr(pr):
    number = f"PR #{pr['number']}"
    trouble = "충돌" if pr_conflict(pr) else "실패" if pr["checks"] == "failing" else None
    if trouble and pr["fix_rounds"] >= PR_FIX_LIMIT:
        return "needs_user", f"수정 {pr['fix_rounds']}회 · 확인 필요"
    if pr["policy"] in ("hold", "manual") and pr["checks"] == "passing" and not trouble:
        action = "승인 필요" if pr["policy"] == "hold" else "수동 머지"
        return "needs_user", f"{number} {action}"
    if trouble:
        return "merging", f"{number} {trouble}"
    detail = {"hold": "보류(hold)", "manual": "수동 머지"}.get(pr["policy"])
    if detail is None:
        detail = "자동머지" if pr["auto_merge"] else "검사 통과" if pr["checks"] == "passing" else "검사 중"
    return "merging", f"{number} {detail}"


def board_entry(task, dispatches, dependencies, dependents, gates, messages, pr, now, resume=None, due=False):
    """Return (group, fact, details) for one task; the first matching group wins."""
    latest = dispatches[-1] if dispatches else None
    if resume is not None:
        phase = "resume-starting" if resume["state"] == "authorized" else latest["phase"]
        reason = resume["action_reason"]
        details = {"phase": phase, "resume_after": resume["resume_after"], "resume_state": resume["state"],
                   "action_reason": reason}
        if resume["trigger"] == "usage-limit":
            details.update(trigger=resume["trigger"], deadline=resume["deadline"],
                           usage_windows=resume["usage_windows"])
            if resume["state"] in ("pending", "claimed") and time.time() >= resume["deadline"]:
                reason = details["action_reason"] = "resume-window-expired"
            if reason in USAGE_ACTIONS:
                return "needs_user", USAGE_ACTIONS[reason], details
        if phase == "resume-pending":
            if reason == "host-approval-required":
                return "needs_user", "재개 호스트 승인 필요", details
            if reason == "side-effects-unconfirmed":
                return "needs_user", "직전 턴의 외부 작업 확인 필요", details
            if resume["trigger"] == "usage-limit" and time.time() < resume["resume_after"]:
                return "in_progress", "사용 한도 리셋 대기", details
            return "in_progress", "자동 재개 준비" if due else "자동 재개 슬롯 대기", details
        if reason in ("runtime-unconfirmed", "confirm-shutdown", "worker-not-created", "resume-context-changed",
                      "resume-window-expired"):
            fact = {"runtime-unconfirmed": "재개 프로세스 확인 필요", "confirm-shutdown": "재개 종료 확인 대기",
                    "worker-not-created": "재개 워커 생성 실패",
                    "resume-context-changed": "재개 세션·작업 환경 확인 필요",
                    "resume-window-expired": "자동 재개 기한 만료"}[reason]
            return "needs_user", fact, details
        if phase == "resume-starting":
            return "in_progress", "재개 시작 확인 중", details
    if latest and latest["phase"] != "closed":
        pending = [m for m in messages.get(latest["id"], ())
                   if m["kind"] == "question" and m["turn"] == latest["turn"]
                   and m["answer"] is None and not m["consumed"]]
        if pending:
            details = {"questions": [{"id": m["id"], "text": m["text"]} for m in pending]}
            if latest["stop_requested"]:
                details["phase"] = latest["phase"]
                return "needs_user", "중단 요청됨, 종료 확인 필요", details
            if latest["phase"] == "waiting" and latest["exit_code"] != 0:
                details["exit_code"] = latest["exit_code"]
            return "needs_user", pending[0]["text"], details
        return "in_progress", elapsed(latest["reserved_at"], now), {"phase": latest["phase"]}
    if latest is None:
        undecided = [g["name"] for g in gates if g["decision"] is None]
        if undecided:
            return "needs_user", f"gate {', '.join(undecided)}", {"gates": undecided}
        waits = []
        for dep in dependencies:
            if not dep["finished"]:
                waits.append(f"#{dep['prerequisite_id']}")
            elif dep["condition"] == "merge" and not dep["merged"]:
                waits.append(f"#{dep['prerequisite_id']} 머지")
        waits += [f"gate {g['name']}" for g in gates if g["decision"] == "reject"]
        if task["worker"] not in ACTIVE_WORKERS:
            waits.append(f"{task['worker']} 비활성")
        if waits:
            return "blocked", "← " + ", ".join(waits), {"waits_on": waits}
        return "in_progress", "대기열", {"queued": True}
    if pr is not None:
        group, fact = board_pr(pr)
        return group, fact, {"pull_request": dict(pr)}
    start_failures = sum(1 for d in dispatches if d["outcome"] == "start-failed")
    if (latest["outcome"] == "start-failed" and start_failures >= 3
            and not latest["abandon_reason"] and not latest["taken_over"]):
        return "needs_user", f"시작 실패 {start_failures}회 · retry --override", {"start_failures": start_failures}
    succeeded = latest["outcome"] == "success"
    if succeeded and not latest["delivered"]:
        return "review", latest["branch"] or f"D{latest['id']}", {}
    if succeeded and task["merged_commit"] is None:
        waiting = [f"#{d['task_id']}" for d in dependents if d["condition"] == "merge" and not d["dispatched"]]
        if waiting:
            return "merging", "→ " + ", ".join(waiting), {"dependents": waiting}
    if succeeded:
        return "done", "머지됨" if task["merged_commit"] else "전달됨", {}
    outcome = latest["outcome"]
    if latest["abandon_reason"]:
        outcome = "abandoned"
    elif latest["taken_over"]:
        outcome = "taken-over"
    group, fact = {
        "abandoned": ("done", "포기됨"),
        "taken-over": ("done", "인계됨"),
        "failure": ("needs_user", "실패"),
        "incomplete": ("needs_user", "미완료"),
        "stopped": ("needs_user", "중지됨"),
        "start-failed": ("needs_user", "시작 실패"),
    }.get(outcome, ("done", outcome or "closed"))
    return group, fact, {"abandon_reason": latest["abandon_reason"]}


def board(db, args, *, include_slots=False):
    now = datetime.now(timezone.utc)
    with transaction(db, write=False):
        run = run_row(db, args.run)
        if include_slots:
            occupied = occupied_slots(db, args.run)
        tasks = db.execute("SELECT * FROM tasks WHERE run_id = ? ORDER BY id", (args.run,)).fetchall()
        dispatches, messages, dependencies, dependents, gates = {}, {}, {}, {}, {}
        for row in db.execute(
            """SELECT d.* FROM dispatches d JOIN tasks t ON t.id = d.task_id
            WHERE t.run_id = ? ORDER BY d.task_id, d.attempt""", (args.run,)
        ):
            dispatches.setdefault(row["task_id"], []).append(row)
        for row in db.execute(
            """SELECT m.* FROM messages m JOIN dispatches d ON d.id = m.dispatch_id
            JOIN tasks t ON t.id = d.task_id WHERE t.run_id = ? ORDER BY m.id""", (args.run,)
        ):
            messages.setdefault(row["dispatch_id"], []).append(row)
        for row in db.execute(
            """SELECT dep.*, p.merged_commit IS NOT NULL AS merged,
                EXISTS (SELECT 1 FROM dispatches d WHERE d.task_id = p.id AND d.outcome = 'success') AS finished,
                EXISTS (SELECT 1 FROM dispatches d WHERE d.task_id = dep.task_id) AS dispatched
            FROM dependencies dep JOIN tasks p ON p.id = dep.prerequisite_id
            WHERE p.run_id = ? ORDER BY dep.task_id, dep.prerequisite_id""", (args.run,)
        ):
            dependencies.setdefault(row["task_id"], []).append(row)
            dependents.setdefault(row["prerequisite_id"], []).append(row)
        for row in db.execute(
            """SELECT tg.task_id, g.name, g.decision FROM task_gates tg
            JOIN gates g ON g.run_id = tg.run_id AND g.name = tg.name
            WHERE tg.run_id = ? ORDER BY tg.task_id, g.name""", (args.run,)
        ):
            gates.setdefault(row["task_id"], []).append(row)
        prs = {row["task_id"]: row for row in db.execute(
            """SELECT p.* FROM pull_requests p JOIN tasks t ON t.id = p.task_id
            WHERE t.run_id = ? AND p.state = 'OPEN'""", (args.run,)
        )}
        resumes = {item["dispatch_id"]: item for item in resume_status(db, args.run)}
        due = {item["dispatch_id"] for item in due_resumes(db, run)}
        host_exits = {(item["dispatch_id"], item["turn"]): item for item in worker_exit_status(db, args.run)}
    groups = {key: [] for key, _ in BOARD_GROUPS}
    for task in tasks:
        history = dispatches.get(task["id"], [])
        latest = history[-1] if history else None
        group, fact, details = board_entry(
            task, history, dependencies.get(task["id"], []), dependents.get(task["id"], []),
            gates.get(task["id"], []), messages, prs.get(task["id"]), now,
            resumes.get(latest["id"]) if latest else None, bool(latest and latest["id"] in due),
        )
        host_exit = host_exits.get((latest["id"], latest["turn"])) if latest else None
        if host_exit and "usage_limit" in host_exit:
            details["usage_limit"] = host_exit["usage_limit"]
        if latest and latest["phase"] == "closed" and latest["outcome"] == "failure":
            if host_exit and host_exit["terminal"] == "approval-blocked":
                group, fact = "needs_user", "호스트 승인 확인 필요"
                details["action_reason"] = host_exit["terminal"]
            elif host_exit and host_exit["terminal"] == "print-timeout":
                group, fact = "needs_user", "출력 시간 초과 · 확인 필요"
                details["action_reason"] = host_exit["terminal"]
            usage = details.get("usage_limit", {})
            if group == "needs_user" and usage.get("kind") in ("usage-limit-candidate", "action-required"):
                reason = details.get("action_reason") or usage.get("action_reason")
                fact = USAGE_ACTIONS.get(reason, fact if details.get("action_reason") else
                                         "사용 한도 확인 후 수동 재개")
                details["action_reason"] = reason
                if usage.get("local_reset_hint"):
                    fact += f" · 현지 시각 안내 {usage['local_reset_hint']}"
        if latest and latest["evidence"] and latest["exit_code"] not in (0, None):
            details["exit_code"] = latest["exit_code"]
            fact += f" · 호스트 종료 {latest['exit_code']}"
        if latest and latest["phase"] == "running" and details.get("phase") != "resume-starting":
            last_update = max(filter(None, (latest["heartbeat_at"], latest["progress_at"])), default=None)
            details.update({key: latest[key] for key in
                            ("phase", "progress_text", "progress_step", "progress_total", "progress_at")})
            details["last_update_at"] = last_update
            details["stalled"] = (last_update is not None
                                  and (now - datetime.fromisoformat(last_update)).total_seconds() > STALL_SECONDS)
            details["diff_stats"] = worktree_diff_stats(latest["worktree"])
        entry = {
            "task_id": task["id"], "worker": task["worker"], "goal": short_goal(task["goal"]),
            "dispatch_id": latest["id"] if latest else None, "fact": fact, **details,
        }
        if task["model"] is not None:
            entry["model"] = task["model"]
        if task["effort"] is not None:
            entry["effort"] = task["effort"]
        groups[group].append(entry)
    result = {"run_id": args.run, "groups": [
        {"key": key, "title": title, "count": len(groups[key]), "tasks": groups[key]}
        for key, title in BOARD_GROUPS
    ]}
    if include_slots:
        result.update(occupied=occupied, slots=run["slots"])
    if args.json:
        result["claude_slots"] = run["claude_slots"]
    return result


def worker_label(task):
    parts = [value for value in (task.get("model"), task.get("effort")) if value]
    if not parts:
        return task["worker"]
    return f"{task['worker']} ({' · '.join(parts)})"


def render_board(result):
    lines = []
    for group in result["groups"]:
        if not group["tasks"]:
            continue
        if lines:
            lines.append("")
        lines.append(f"{group['title']} ({group['count']})")
        for task in group["tasks"]:
            facts = [task["fact"]]
            if task.get("phase") == "resume-pending" and task.get("trigger") == "usage-limit":
                due = datetime.fromtimestamp(task["resume_after"], timezone.utc).astimezone()
                facts.append(f"{due:%m-%d %H:%M:%S %Z}")
            if task.get("stalled"):
                facts.append("⚠ 정체")
            if task.get("progress_step") is not None:
                facts.append(f"{task['progress_step']}/{task['progress_total']} 단계")
            if task.get("progress_text"):
                facts.append("".join(char if char.isprintable() else " " for char in task["progress_text"]))
            if task.get("diff_stats") is not None:
                diff = task["diff_stats"]
                facts.append(f"{diff['files']}개 파일 +{diff['added']} -{diff['deleted']}")
            if task.get("last_update_at"):
                facts.append(task["last_update_at"])
            lines.append(f"  #{task['task_id']} {worker_label(task)} {task['goal']}  " + " · ".join(facts))
    return "\n".join(lines)


BOARD_CSS = """
:root {
  color-scheme: light dark;
  --bg: #f4f5f7; --card: #fff; --text: #17202d; --muted: #4b5868;
  --line: #d5dbe3; --accent: #235bbd; --focus: #edf4ff; --stall: #a03917;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #141922; --card: #1d2531; --text: #e9eef6; --muted: #b3bfce;
    --line: #3c4859; --accent: #8db7ff; --focus: #202f48; --stall: #ffad8a;
  }
}
* { box-sizing: border-box; }
body {
  max-width: 76rem; margin: 0 auto; padding: clamp(1rem, 4vw, 2.5rem);
  background: var(--bg); color: var(--text);
  font: 1rem/1.45 system-ui, sans-serif; overflow-wrap: anywhere;
}
header, h2, .task-meta, .stats {
  display: flex; align-items: baseline; flex-wrap: wrap; gap: .35rem .65rem;
}
header { justify-content: space-between; border-bottom: 1px solid var(--line); padding-bottom: 1rem; }
h1, h2, p { margin: 0; }
h1 { font-size: 1.5rem; }
main { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 19rem), 1fr)); gap: 1rem; }
section { min-width: 0; }
h2 { font-size: 1rem; padding: 1rem 0 .5rem; }
article {
  margin-bottom: .5rem; padding: .75rem; border: 1px solid var(--line);
  border-radius: .5rem; background: var(--card);
}
article p { margin-top: .3rem; }
.needs_user article { border-inline-start: .25rem solid var(--accent); background: var(--focus); }
article.stalled { border-color: var(--stall); }
.stall { color: var(--stall); font-weight: 600; }
.count, .task-meta, .stats, .fact { color: var(--muted); font-variant-numeric: tabular-nums; }
.task-meta, .stats, .fact { font-size: .875rem; }
.goal { font-weight: 600; }
.track { height: .3rem; margin-top: .55rem; border-radius: 1rem; background: var(--line); overflow: hidden; }
.track span { display: block; height: 100%; background: var(--accent); }
.stalled .track span { background: var(--stall); }
"""


def render_board_card(task, running):
    stalled = running and task["stalled"]
    fact = escape(task["fact"])
    if task.get("phase") == "resume-pending":
        due = datetime.fromtimestamp(task["resume_after"], timezone.utc)
        pattern = "%m-%d %H:%M:%S %Z" if task.get("trigger") == "usage-limit" else "%H:%M:%S"
        label = escape(due.astimezone().strftime(pattern))
        fact += f' · <time datetime="{due.isoformat()}">{label}</time>'
    markup = [
        '<article class="stalled">' if stalled else '<article>',
        f'<div class="task-meta"><strong>#{task["task_id"]}</strong> {escape(worker_label(task))}</div>',
        f'<p class="goal">{escape(task["goal"])}</p>',
        f'<p class="fact">{fact}</p>',
    ]
    if running:
        stats = []
        step, total = task["progress_step"], task["progress_total"]
        if step is not None:
            markup.append(f'<div class="track" aria-hidden="true"><span style="width: {100 * step / total:g}%"></span></div>')
            stats.append(f"<span>{step}/{total}</span>")
        if task["progress_text"]:
            markup.append(f'<p>{escape(task["progress_text"])}</p>')
        diff = task["diff_stats"]
        if diff is not None:
            stats.append(f'<span>{diff["files"]}개 파일</span><span>+{diff["added"]} −{diff["deleted"]}</span>')
        if task["last_update_at"]:
            updated = datetime.fromisoformat(task["last_update_at"]).astimezone()
            stats.append(f'<time>{updated:%H:%M:%S}</time>')
        if stalled:
            stats.append('<span class="stall">정체</span>')
        if stats:
            markup.append('<p class="stats">' + "".join(stats) + "</p>")
    markup.append("</article>")
    return "\n".join(markup)


def render_board_html(result, refresh):
    markup = [
        '<!doctype html>', '<html lang="ko">', '<head>', '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
    ]
    if refresh is not None:
        markup.append(f'<meta http-equiv="refresh" content="{refresh}">')
    markup.extend([
        f'<title>Run #{result["run_id"]}</title>',
        f'<style>{BOARD_CSS}</style>', '</head>', '<body>',
        f'<header><h1>Run #{result["run_id"]}</h1>'
        f'<span class="count">{result["occupied"]}/{result["slots"]}</span></header>',
        '<main>',
    ])
    for group in result["groups"]:
        markup.append(f'<section class="{escape(group["key"])}">')
        markup.append(f'<h2>{escape(group["title"])} <span class="count">{group["count"]}</span></h2>')
        for task in group["tasks"]:
            running = group["key"] == "in_progress" and task.get("phase") == "running"
            markup.append(render_board_card(task, running))
        markup.append("</section>")
    return "\n".join([*markup, "</main>", "</body>", "</html>", ""])


def write_board_html(path, markup):
    temp = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temp = Path(file.name)
            file.write(markup)
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def board_finished(result):
    populated = {group["key"] for group in result["groups"] if group["tasks"]}
    return populated == {"done"}


def board_html(db, args, db_path):
    if args.html is True:
        path = db_path.parent / "boards" / f"run-{args.run}.html"
    else:
        path = args.html.expanduser().absolute()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        while True:
            result = board(db, args, include_slots=True)
            finished = board_finished(result)
            refresh = None if finished else args.watch or 5
            write_board_html(path, render_board_html(result, refresh))
            if finished or args.watch is None:
                return {"path": str(path), "finished": finished}
            time.sleep(args.watch)
    except KeyboardInterrupt:
        if args.watch is None:
            raise
        result = board(db, args, include_slots=True)
        write_board_html(path, render_board_html(result, None))
        return {"path": str(path), "finished": False}
