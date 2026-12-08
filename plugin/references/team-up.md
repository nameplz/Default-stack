# Coordinate a run with team-up

Use one coordinator for one active Run in one local Git repository. Start only workers owned by the Run. Keep their execution handles and SQLite records so you can recover after a coordinator restart.

Use `claude`, `codex`, `cursor`, or `agy` for Tasks. `cursor` runs Grok Build.

## Identify the host and open the Run

1. In the Claude desktop app's Code tab, use the host's side-session tools when they are available. Note whether the current turn came from the user or a background notification. In the Claude Code CLI, use shell jobs for external workers. In an interactive Codex CLI session, follow the [Codex coordinator procedure](team-up/codex-coordinator.md#codex-coordinator). In an interactive agy session, follow the [agy coordinator procedure](team-up/agy.md#agy-coordinator). In the Cursor editor Agent chat or an interactive Grok Build session, follow the [Cursor coordinator procedure](team-up/cursor.md#cursor-coordinator).
2. Use Python 3 with the SQLite WAL-reset fix for the coordinator and worker commands. For Claude workers, use the same executable in the Bash allow rule. `init` and `status` warn if the current Python uses an affected version. The fix is in SQLite 3.51.3 and later, with backports starting at 3.44.6 and 3.50.7 on their respective branches. [SQLite's WAL-reset notes](https://www.sqlite.org/wal.html#the_wal_reset_bug)
3. Resolve `scripts/team_up.py` relative to the installed `SKILL.md`. Set `script` to its absolute path and `python` to the selected Python executable. Run `init` from the target repository before any worker connects. Keep the absolute DB path returned by `init`. Set `db` to that path and `state_dir` to its parent. Give each worker the same DB path. Worktree and merge checks use the Git common directory saved at `init`, so with an absolute `--db` path they work from any directory.
4. On pickup, reuse the saved DB path and open the existing Run with `status <run-id>`. Reconcile its worker handles, worktrees, unprocessed events, and pending questions before reserving anything. The DB path defaults to `~/.local/state/default-stack/team-up/<repo-id>.db`. The ID is the first 16 hex digits of the SHA-256 of the real path returned by `git rev-parse --path-format=absolute --git-common-dir`.
5. For a new Run, use `run-create --goal <goal> --slots <count>`. Set `--claude-slots <count>` to cap concurrent Claude workers. The default is 2 and the maximum is 3. Keep the Run ID for pickup. Set `--base <ref>` when a dependency requires a merge into a designated branch. Use `task-create` to record each Task's worker type, goal, editable paths, and required completion evidence. Add optional `--model <model>` and `--effort <level>` to override a Task's model or reasoning effort; omit them to keep the worker CLI's default. Create prerequisites first. Use `--after` for a completion dependency and `--after-merge` for a merge dependency. Add any user decision gate with `--gate <name>`. Record the user's decision with `gate` before dispatching dependent work.

Use the local script's `--help` for command arguments. The examples put `--db` before the subcommand. Replace the shell variables and example values with the actual Run values. Replace the example `python3` with the selected executable if you use a different one.

## Record a gate decision

Map a clear user approval to `gate <run-id> <name> --decision approve` and a clear rejection to `--decision reject`. Put the user's explanation in `--note <text>`. Ask for clarification if the answer gives neither decision. Leave the gate undecided while you wait.

A rejected Task stays blocked. If the user later approves the same gate, record `--decision approve` and check the Task's other prerequisites before reserving. This lets the user revisit a decision without recreating Tasks or dependencies. Approval is final for that gate because dependent work may already have started.

## Reserve before launching

Use `reserve <run-id>` to check Task dependencies, decision gates, and slot capacity. Use `--task <task-id>` when selecting a specific Task. The command returns `null` and exits with code 0 if no slot or eligible Task is available. Launch only when the command returns a Dispatch. Keep its Task ID, Dispatch ID, and attempt number.

Use a distinct linked worktree and branch for each worker that edits. For CLI workers and desktop side sessions, reserve the intended path and branch with `--worktree` and `--branch`. Create that worktree from the appropriate base revision and verify it against `git worktree list --porcelain`. For a host-created worktree, use `register` to record the assigned path and branch as soon as they become available. Use the [main checkout review procedure](team-up/review-main.md#review-the-live-patch-in-the-main-checkout) when a Task needs the user's uncommitted changes.

Call `begin <dispatch-id>` immediately before starting or resuming the worker. Use the returned turn in the brief and in later host reports. Use `started --runtime <handle>` to save the process or tool handle. For a PID, include its process start identity. Save `--session <id>` when the host returns it. If the coordinator stops before recording the handle, leave the slot reserved until you can establish whether the worker started. Use a background shell-tool job or another host-owned handle that can observe the process exit. Save each worker's output under the state directory with the Dispatch ID and turn in the filename.

### Worker brief

Give each worker a filled-in brief. Include the exact commands with concrete paths and IDs.

Use `note <run-id> <text>` as coordinator to record decisions, conventions, and pitfalls that apply across Tasks. Use `status <run-id>` to read all notes. Paste the `notes` text returned by `begin` into the brief for each turn. It contains the latest notes first and marks truncation at 4 KiB.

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

For Claude, use unquoted Python, script, and DB paths with no spaces or shell metacharacters. If a path needs quoting, use a shell-safe wrapper or symlink path to the same executable, script, or DB. Use the exact same Python and script prefix in the Claude Bash allow rule. Give Claude one command per Bash call. Leave out `cd`, `&&`, and pipes. For Codex, quote paths as needed for its shell.

Supply a status command and a diff against `HEAD` scoped to the Task's editable paths. For each planned new file, supply a separate `git diff --no-index` command against `/dev/null`. Exit code 1 from that command means it found differences. If the worker needs a diff command for another untracked file, have it record a question with the path. Check the path against the Task's edit scope before adding the command to the follow-up brief. Omit the `Diff` line for read-only Tasks.

Use the following commands as examples for the brief. Replace the evidence JSON with the worker's full result. Use `status: "failure"` for a failed result. Use `changed_code: false` for a result with no code changes.

```sh
/opt/python/bin/python3 /opt/team-up/team_up.py --db /var/tmp/team-up/state.db heartbeat 12 --turn 1
/opt/python/bin/python3 /opt/team-up/team_up.py --db /var/tmp/team-up/state.db progress 12 --turn 1 --step 1/3 'Inspect the existing migration'
/opt/python/bin/python3 /opt/team-up/team_up.py --db /var/tmp/team-up/state.db record 12 --turn 1 'Which path should I use?'
/opt/python/bin/python3 /opt/team-up/team_up.py --db /var/tmp/team-up/state.db done 12 --turn 1 --evidence '{"status":"success","result":"Full result with test output","verification":[{"command":"/usr/bin/python3 -m unittest","exit_code":0,"location":"completion report result"}],"changed_code":true,"diff":"<Git patch output encoded as a JSON string>"}'
/opt/python/bin/python3 /opt/team-up/team_up.py --db /var/tmp/team-up/state.db done 12 --turn 1 --evidence-file /var/tmp/team-up/evidence-12-t1.json
```

Use `progress <dispatch-id> --turn N [--step k/n] <text>` during the active running turn. Use `1 <= k <= n` and at most 200 characters of text. Omit `--step` to keep the reported step and total. Each report refreshes the heartbeat and records a `progress` event. `wait` continues waiting for an actionable event or its timeout. `begin` clears the prior turn's progress.

Use one terminal path per turn. A worker that records a blocking question ends the turn instead of running `done`. Preserve the worker log and Git patch before cleanup.

## Process questions and wake events

For ordinary questions, the worker uses `record` and ends the turn. Present unresolved questions to the user. Save the answer with `answer` and include it in the follow-up brief. Use `instruct` to store other follow-up instructions against the same Dispatch before sending them. Resume the same session and worktree after confirming that the previous turn has ended. Include the new turn number in worker commands. A Dispatch waiting for an answer still owns its slot.

Use `instruct <dispatch-id> <text>` to queue instructions during a turn, after `done`, or after confirmed exit. Instructions added during a turn remain pending when that turn reports `done`. To follow up on a completed Dispatch, record its exit with `exited` and call `begin <dispatch-id>` when a slot is available. Use the same session and checkout. Include the pending instructions from `messages` with `kind: "instruction"` and `consumed: 0`, along with the new turn number. A completion in a later turn marks the instructions from its brief consumed. Use the new completion report for delivery. The `completion-followed-up` event retains the previous report.

An unanswered question from a turn that reported `done` is stale and `answer` refuses it. If the user wants the answer acted on, restate it as an `instruct` follow-up. Keep a completed worktree available if a follow-up is pending. For a Dispatch you cannot resume, report the reason and use the stored instructions to brief any replacement.

Use `ask --timeout <seconds>` only when the worker must continue in the same turn. Poll the existing shell job. If the command exits with code 124, end the turn and leave the question in the DB for the next turn. If a host already provides an App Server Plan-mode connection, its blocking `item/tool/requestUserInput` is another same-turn path. Keep the question and answer in the Dispatch record. Use the shell or next-turn workflow for regular `codex exec`.

`wait` returns on a worker `question` or `done` event, or on timeout. Confirm exit through the worker's host notification or by polling its shell session. `turn-ended` and `exited` stay in the DB as coordinator reports and advance the cursor without triggering a wake. Read current state on each return. Process pending questions and reports, reconcile exits, then reserve ready Tasks. Pass the returned cursor to `ack` after processing, even if the event list is empty. A restart can replay unacknowledged actionable events.

If the current turn has no runtime handle, `turn-ended` and `exited` warn on stderr and still save the report. This lets you record a confirmed exit after a missed `started`. An `exited --start-failed` report has no runtime warning.

If worker activity is still expected in the Claude desktop app's Code tab, start `wait <run-id> --timeout 30` as a background Bash job and end the turn. The job's completion wakes the coordinator. In an active CLI coordinator, poll with `wait <run-id> --timeout 30` and reconcile after each return. If the CLI coordinator exits, resume its saved session and name the absolute DB path and Run ID in the prompt. Use `claude -p --resume <coordinator-session-id>` for Claude Code CLI. For Codex CLI, follow the [Codex coordinator pickup procedure](team-up/codex-coordinator.md#codex-coordinator). For agy, follow the [agy coordinator pickup procedure](team-up/agy.md#agy-coordinator). For Cursor, follow the [Cursor coordinator pickup procedure](team-up/cursor.md#cursor-coordinator).

## Report progress with the board

When you report progress to the user, run `board <run-id>` and show its output as is. It is read-only and places each Task in one group: 내 차례 (unanswered questions, undecided gates, failed, stopped, or incomplete Dispatches, print timeouts shown as `출력 시간 초과 · 확인 필요`, three start failures, and PRs needing user action), 진행 중 (open Dispatches and ready Tasks marked 대기열), 검토 대기, 머지 중, 막힘 (with `←` naming what the Task waits on), and 완료. When a Task has `--model` or `--effort`, the text and HTML boards show them in parentheses next to the worker name and `board --json` includes `model` and `effort` on that entry. A waiting Dispatch with an unanswered question stays in 내 차례. After you save the answer with `answer`, that open Dispatch is 진행 중 until `begin`. Lead with the 내 차례 items. Use `board <run-id> --json` or `board <run-id> --html` for the same groups, and `status` when you need the raw records.

If you record `stop` while that question is still unanswered, `board`, `board --json`, and `board --html` keep the Task in 내 차례. The fact is `중단 요청됨, 종료 확인 필요`. The Dispatch stays `waiting` and keeps its slot. `answer` is refused while that stop request is recorded. Confirm that the worker is gone, then run `exited <dispatch-id> --turn <turn> --code <code> --stopped`. The Dispatch closes with outcome `stopped` and the slot is free.

Running Dispatches show their reported step and text, worktree diff stats, last update time, and a stall marker after 30 minutes without a heartbeat or progress report. The coordinator counts changes against `HEAD` and includes untracked files. Binary files contribute zero lines.

Running entries in `board --json` include `progress_text`, `progress_step`, `progress_total`, and `progress_at`. Unreported values are `null`. `last_update_at` is the latest heartbeat or progress timestamp in UTC, and `stalled` is a boolean. `diff_stats` contains `files`, `added`, and `deleted`, or is `null` when the worktree is unavailable.

Run `board <run-id> --html [<path>] [--watch <seconds>]` and open the file in the app's browser pane. The default path is `boards/run-<run-id>.html` next to the State DB. Omit `--watch` to write the file once.

Use a positive whole number with `--watch` to keep the board current. When every Task is in 완료, the watch stops and leaves a final page without refresh. Ctrl+C stops the watch and saves the current board without refresh. At the end of the Run, report the board path to the user. Delete the file only after the user confirms.

## Stop or retry

- Treat an overdue heartbeat as a prompt to inspect the saved handle and start identity. Check the host or supervisor for current liveness. Keep the slot and worktree reserved while liveness is unknown.
- Use `stop` to record a request. Ask the host to stop only the worker owned by that Dispatch. After confirmed termination, run `worker-reconcile` for a wrapper turn with a host exit report, or record `exited --stopped` with the current turn and exit code for a direct launch. If the user abandons an active assignment, use `abandon --reason` and confirm shutdown. Abandoning a Dispatch before its exit is recorded takes precedence over its completion report. A dependent Task with `--after` still needs a successful completion.
- If a wrapper fails to create a child, use `worker-reconcile` with the current turn. It returns the slot after confirming that the journal records `created: false` and there is no runtime record. For a failed direct launch on the first turn, use `exited --start-failed` after confirming there is no live worker. Use `retry` on a failed or incomplete Dispatch only after confirmed termination. The new Dispatch records the previous ID as `retry_of` and increments the attempt number. For linked placements, give the replacement a new worktree and preserve any undelivered work in the old worktree. For a main checkout review, leave out the worktree options to reuse the recorded placement and apply the review permissions again. Defer retries for permission or installation failures until the cause changes.
- After three start failures for a Task, report the cause to the user. Use `retry <dispatch-id> --override` only when the user confirms the cause has changed and instructs you to retry. The override allows one attempt and records a `retry-override` event.
- A turn event or process exit alone does not complete a Task. A normal turn that records a question stays available for an answer. A worker that exits without a report or a resumable question leaves the Task incomplete.

## Deliver and clean up

1. After confirming worker exit, read the completion report and check the branch and verification evidence. Check the full worktree status against the Task's edit scope. For working-tree changes, rerun the brief's Git commands and compare their patch output with the worker's report before staging. Deliver the branch, commit or diff, and verification evidence to the user and record delivery. For PR delivery, hand off to [ship-it](ship-it.md) when the user invokes it. For a merge dependency, confirm the required `verify` check passed and the specified default branch contains the needed change before recording the merge.
2. Use `takeover` or `keep-open` before handing control to the user. Preserve the session and worktree in either case. Once the user takes over, stop sending instructions to the worker. Keep tracking the active turn until the host confirms it ended.
3. Use `cleanup` to list linked worktree candidates with confirmed exit and recorded delivery. Pending instructions block cleanup until consumed or the Dispatch is abandoned. Retain worktrees without a report for manual reconciliation. Before removing a candidate, confirm team-up ownership and worker exit. Recheck the recorded path and branch against Git. Check `git status --porcelain --untracked-files=all` in the worktree and confirm all results are delivered. Skip any worktree with changes, an unknown worker state, or a preservation request. If the host already removed the worktree, reconcile that with Git instead of substituting another path.
4. Use regular `git worktree remove` after the checks pass. Preserve the branch, durable evidence, and DB. Delete the DB only on an explicit user request.

## Limits

Run on a single machine in one local repository. Keep the coordinator's watch scoped to one Run. Coordination in the Codex Desktop app and Codex App Server is unverified and unsupported. Codex shell-session survival across coordinator exit, maximum Codex shell wait, CLI background `wait` auto-wake, and live desktop takeover of external Codex threads remain unverified. agy auto-wake (background task wake, timers, `/swarm`, and `agy acp`) is unverified. In agy, Auto mode without `--sandbox` can bypass the command sandbox. Independent worker limits and WAL lock wait with dozens of workers also remain unverified. For the Orca migration, the user controls when to disable `~/.agents/skills/orchestration`.

Use official, unmodified `claude`, `codex`, `grok`, and `agy` binaries. team-up never reads, copies, or passes another tool's credentials. Each tool signs in through its own login. One user runs team-up on that user's own repositories. Do not use shared accounts. `run-create --claude-slots` caps concurrent Claude workers. The default is 2 and the maximum is 3. See Terms basis in the README Team-up section. Background shell job survival in the Cursor editor agent is unverified.
