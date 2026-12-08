# Coordinate a run with team-up

One coordinator manages one active Run per local Git repository. Start only its workers and keep their handles and SQLite records for pickup. Tasks use `claude`, `codex`, `cursor` (Grok Build), or `agy`.

## Identify the host and open the Run

1. Claude desktop Code tab: use side-session tools when available; note whether the turn came from the user or a background notification. Claude Code CLI: use shell jobs for external workers. Interactive Codex CLI: follow the [Codex coordinator procedure](team-up/codex-coordinator.md#codex-coordinator). Interactive agy: the [agy coordinator procedure](team-up/agy.md#agy-coordinator). Cursor editor Agent chat or interactive Grok Build: the [Cursor coordinator procedure](team-up/cursor.md#cursor-coordinator).
2. Use Python 3 with the SQLite WAL-reset fix (SQLite 3.51.3+, or backports 3.44.6+ and 3.50.7+ on their branches) for all commands, and the same executable in the Claude workers' Bash allow rule. `init` and `status` warn on an affected version. [SQLite's WAL-reset notes](https://www.sqlite.org/wal.html#the_wal_reset_bug)
3. Set `script` to the absolute path of `scripts/team_up.py` (relative to the installed `SKILL.md`) and `python` to the executable. Run `init` in the target repository before any worker connects; set `db` to the absolute DB path it returns, `state_dir` to its parent, and give every worker that path. Worktree and merge checks use the Git common directory saved at `init`, so an absolute `--db` works anywhere.
4. On pickup, run `status <run-id>` on the saved DB and reconcile worker handles, worktrees, unprocessed events, and pending questions before reserving. The default DB path is `~/.local/state/default-stack/team-up/<repo-id>.db`; the ID is the first 16 hex digits of the SHA-256 of the real path from `git rev-parse --path-format=absolute --git-common-dir`.
5. Create a Run with `run-create --goal <goal> --slots <count>`; keep the Run ID. `--claude-slots <count>` caps concurrent Claude workers (default 2, max 3). `--base <ref>` sets the branch for merge dependencies. `task-create` records each Task's worker type, goal, editable paths, and required evidence; `--model <model>` and `--effort <level>` override the worker CLI's defaults. Create prerequisites first; `--after` adds a completion dependency, `--after-merge` a merge dependency, `--gate <name>` a user decision gate. Record decisions with `gate` before dispatching dependent work.

See the script's `--help` for arguments. Examples put `--db` before the subcommand; substitute real Run values and the selected `python3`.

## Record a gate decision

Record clear approval as `gate <run-id> <name> --decision approve`, clear rejection as `--decision reject`, and the user's explanation as `--note <text>`. Otherwise ask for clarification and leave the gate undecided.

A rejected Task stays blocked. If the user later approves, record `--decision approve` and check the Task's other prerequisites before reserving; nothing needs recreating. Approval is final, since dependent work may have started.

## Reserve before launching

`reserve <run-id>` checks dependencies, gates, and slots. `--task <task-id>` picks a Task. No slot or eligible Task yields `null` and exit 0. Launch only on a returned Dispatch. Keep both IDs and the attempt.

Each editing worker gets its own linked worktree and branch. CLI workers and desktop side sessions reserve them with `--worktree` and `--branch`; create the worktree from the right base and verify with `git worktree list --porcelain`. `register` a host-created worktree's path and branch once known. Use the [main checkout review procedure](team-up/review-main.md#review-the-live-patch-in-the-main-checkout) when a Task needs the user's uncommitted changes.

Call `begin <dispatch-id>` right before starting or resuming the worker; use its turn in the brief and reports. Save `started --runtime <handle>` (a PID includes its start identity) and `--session <id>` if returned. If the coordinator stops before recording it, keep the slot until you know whether the worker started. Use a background shell job or other host-owned handle that sees exit. Save worker output in the state directory, named by Dispatch ID and turn.

### Worker brief

Fill in exact commands, paths, and IDs. Save shared decisions, conventions, and pitfalls with `note <run-id> <text>`. `status <run-id>` lists all notes. Paste `notes` from `begin` into each brief (newest first, truncation marked at 4 KiB).

```text
Run: <run ID>
Task: <task ID>
Dispatch: <dispatch ID>
Turn: <turn number>
Worktree and branch: <absolute worktree path and branch>
Goal: <deliverable>
Run notes: <notes from begin>
Edit only: <paths>
Verify: <exact commands, one per shell call, and expected evidence>
Diff: <exact read-only Git commands for the editable paths>
State DB: <absolute DB path>
Python: <selected executable>
Script: <absolute script path used in the commands>

Run each supplied command in its own shell call from the assigned worktree.
Report the step count once you have a plan. Send one progress line whenever the step changes.
Keep the command prefix exactly as supplied. If a required tool call is denied,
record a question naming the denied tool and path or command. Record any blocking
question once and end the turn.
Finish with a done report containing the full result and verification evidence.
If you changed code, run the supplied Git commands after verification and copy
the Git patch output verbatim into the evidence's diff field. If you edit again,
rerun verification and capture the new patch.
Leave Git staging, commits, and delivery to the coordinator.
```

For Claude, Python, script, and DB paths must be unquoted without spaces or shell metacharacters (else use a shell-safe wrapper or symlink) and match the Bash allow rule prefix; one command per Bash call, no `cd`, `&&`, or pipes. For Codex, quote as its shell needs.

Supply a status command, a diff against `HEAD` scoped to the editable paths, and a `git diff --no-index` against `/dev/null` per planned new file (exit 1 means differences). For other untracked files the worker records a question with the path; check it against the edit scope before adding a command to the next brief. Read-only Tasks omit `Diff`.

Example commands; put the full result in the evidence, with `status: "failure"` on failure and `changed_code: false` if no code changed.

```sh
/opt/python/bin/python3 /opt/team-up/team_up.py --db /var/tmp/team-up/state.db heartbeat 12 --turn 1
/opt/python/bin/python3 /opt/team-up/team_up.py --db /var/tmp/team-up/state.db progress 12 --turn 1 --step 1/3 'Inspect the existing migration'
/opt/python/bin/python3 /opt/team-up/team_up.py --db /var/tmp/team-up/state.db record 12 --turn 1 'Which path should I use?'
/opt/python/bin/python3 /opt/team-up/team_up.py --db /var/tmp/team-up/state.db done 12 --turn 1 --evidence '{"status":"success","result":"Full result with test output","verification":[{"command":"/usr/bin/python3 -m unittest","exit_code":0,"location":"completion report result"}],"changed_code":true,"diff":"<Git patch output encoded as a JSON string>"}'
/opt/python/bin/python3 /opt/team-up/team_up.py --db /var/tmp/team-up/state.db done 12 --turn 1 --evidence-file /var/tmp/team-up/evidence-12-t1.json
```

`progress <dispatch-id> --turn N [--step k/n] <text>` runs in the active turn, with `1 <= k <= n` and text up to 200 characters; without `--step` the prior step stays. Each report refreshes the heartbeat and records a `progress` event, which `wait` ignores. `begin` clears the prior turn's progress.

One terminal path per turn: a worker recording a blocking question ends the turn without `done`. Preserve the worker log and Git patch before cleanup.

## Process questions and wake events

For ordinary questions, workers `record` the question and end the turn. Show it to the user, save the reply with `answer`, and include it in the next brief. Save other follow-ups with `instruct`. After turn end, resume the same session and worktree with the new turn number. Unanswered questions retain the Dispatch slot.

`instruct <dispatch-id> <text>` queues instructions during a turn, after `done`, or after confirmed exit; mid-turn ones stay pending after `done`. To follow up a completed Dispatch, record `exited`, then `begin <dispatch-id>` when a slot frees, same session and checkout, passing the new turn and pending `messages` with `kind: "instruction"` and `consumed: 0`. The later completion marks them consumed and is the one to deliver; `completion-followed-up` keeps the old report.

`answer` refuses a question from a turn that reported `done` as stale; restate it via `instruct`. Keep a completed worktree while a follow-up is pending. If a Dispatch cannot resume, report why and brief any replacement from stored instructions.

`ask --timeout <seconds>` is only for a worker that must continue the same turn; poll the shell job. On exit 124, end the turn, leaving the question for the next. An existing App Server Plan-mode connection may use its blocking `item/tool/requestUserInput` instead, keeping the Q&A in the Dispatch record. Regular `codex exec` uses the shell or next-turn flow.

`wait` returns on a worker `question` or `done` event, or timeout. Confirm exits by host notification or shell poll. `turn-ended` and `exited` advance the cursor without a wake. On each return, read state, handle questions and reports, reconcile exits, reserve ready Tasks, then `ack` the cursor even with no events; a restart can replay unacknowledged ones.

Without a runtime handle, `turn-ended` and `exited` warn on stderr but still save, so a confirmed exit can follow a missed `started`; `exited --start-failed` does not warn.

While workers are active, run `wait <run-id> --timeout 30`. In the Claude desktop Code tab, run it as a background Bash job and end the turn. Job completion wakes you. CLI coordinators poll and reconcile each return. On CLI exit, resume with the absolute DB path and Run ID. Use `claude -p --resume <coordinator-session-id>` or follow pickup for [Codex](team-up/codex-coordinator.md#codex-coordinator), [agy](team-up/agy.md#agy-coordinator), or [Cursor](team-up/cursor.md#cursor-coordinator).

## Report progress with the board

To report progress, show read-only `board <run-id>` output as is. Each Task is in one group: 내 차례 (unanswered questions, undecided gates, failed, stopped, or incomplete Dispatches, print timeouts as `출력 시간 초과 · 확인 필요`, three start failures, PRs needing user action), 진행 중 (open Dispatches and ready Tasks marked 대기열), 검토 대기, 머지 중, 막힘 (`←` names what it waits on), and 완료. `--model`/`--effort` show in parentheses after the worker name on text and HTML boards, and as `model` and `effort` in `board --json`. A Dispatch awaiting an answer is 내 차례; after `answer`, 진행 중 until `begin`. Lead with 내 차례. `board <run-id> --json` and `board <run-id> --html` give the same groups; `status` gives raw records.

If `stop` is recorded while that question is unanswered, all boards keep the Task in 내 차례 as `중단 요청됨, 종료 확인 필요`; the Dispatch stays `waiting` with its slot and `answer` is refused. Once the worker is gone, `exited <dispatch-id> --turn <turn> --code <code> --stopped` closes it as `stopped` and frees the slot.

Running Dispatches show step and text, diff stats against `HEAD` (including untracked files, zero lines for binaries), last update, and a stall marker after 30 minutes without heartbeat or progress. `board --json` adds `progress_text`, `progress_step`, `progress_total`, and `progress_at` (`null` for unreported values). It also adds `last_update_at` (latest heartbeat or progress, UTC), boolean `stalled`, and `diff_stats` (`files`, `added`, `deleted`, or `null` without a worktree).

Open `board <run-id> --html [<path>] [--watch <seconds>]` output in the app's browser pane. The default is `boards/run-<run-id>.html` beside the State DB. Without `--watch` it writes once. A positive integer `--watch` refreshes until all Tasks are 완료 or you press Ctrl+C, then saves a static page. Report the path at Run end. Delete it only with user confirmation.

## Stop or retry

- On an overdue heartbeat, inspect the saved handle and start identity and ask the host or supervisor about liveness; keep slot and worktree until known.
- `stop` records a request; ask the host to stop only that Dispatch's worker. Once terminated, run `worker-reconcile` for a wrapper turn with a host exit report, or `exited --stopped` with turn and exit code for a direct launch. If the user abandons an active assignment, `abandon --reason` and confirm shutdown. Abandoning before exit is recorded overrides the completion report; a dependent `--after` Task still needs a successful completion.
- If a wrapper fails to create a child, `worker-reconcile` with the current turn frees the slot once the journal shows `created: false` and no runtime record. For a failed first-turn direct launch, use `exited --start-failed` once no worker is live. `retry` a failed or incomplete Dispatch only after confirmed termination; the new one records `retry_of` and the next attempt number. Linked placements get a new worktree; keep undelivered work in the old. A main checkout review omits worktree options to reuse its placement and reapplies review permissions. Defer retries for permission or installation failures until the cause changes.
- After three start failures, report the cause. Use `retry <dispatch-id> --override` only when the user confirms the cause changed and asks; it allows one attempt and records a `retry-override` event.
- A turn event or process exit alone does not complete a Task. A turn with a recorded question awaits an answer; exit without a report or resumable question leaves it incomplete.

## Deliver and clean up

1. After confirmed exit, check the report's branch and evidence and the full worktree status against scope. Before staging, rerun the brief's Git commands and compare the working-tree patch with the report. Deliver the branch, commit or diff, and evidence. Record delivery. For PRs, use [ship-it](ship-it.md) when invoked. Before recording a merge dependency, confirm required `verify` passed and the default branch contains the change.
2. Run `takeover` or `keep-open` before handing control to the user; both keep the session and worktree. After takeover, stop instructing the worker but track the turn until the host reports it ended.
3. `cleanup` lists linked worktrees with exit and delivery recorded and pending instructions consumed or abandoned. Reconcile missing reports manually. Before removal, confirm team-up ownership, exit, path and branch in Git, clean `git status --porcelain --untracked-files=all`, and full delivery. Skip dirty worktrees, unknown worker state, and preservation requests. Reconcile host-removed worktrees with Git at the recorded path.
4. Then run regular `git worktree remove`. Keep the branch, durable evidence, and DB; delete the DB only if the user asks.

## Limits

Single machine, one local repository, watch scoped to one Run. Codex Desktop app and Codex App Server coordination is unverified and unsupported. Unverified: Codex shell-session survival across coordinator exit, maximum Codex shell wait, CLI background `wait` auto-wake, live desktop takeover of external Codex threads, agy auto-wake (background task wake, timers, `/swarm`, `agy acp`), independent worker limits, WAL lock wait with dozens of workers, and background shell job survival in the Cursor editor agent. In agy, Auto mode without `--sandbox` can bypass the command sandbox. For the Orca migration, the user decides when to disable `~/.agents/skills/orchestration`.

Use official, unmodified `claude`, `codex`, `grok`, and `agy` binaries. team-up never reads, copies, or passes another tool's credentials; each tool uses its own login. One user, own repositories, no shared accounts. `run-create --claude-slots` caps concurrent Claude workers (default 2, max 3). See Terms basis in the README Team-up section.
