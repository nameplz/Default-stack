# Cursor and Grok Build

## Cursor coordinator

Use the Cursor editor Agent chat or interactive Grok Build (`grok --cwd "$repo"`) in the target repository.

DB commands match the Claude, Codex, and agy hosts: `init`, `run-create`, `task-create`; `reserve`, `begin`; `worker-turn` to launch `cursor` and `worker-reconcile` to record its session and exit; `started`, `turn-ended`, `exited` for workers outside the wrapper; `wait`, `ack`, `status`; `delivered`, `cleanup`.

Run `claude`, `codex`, `cursor`, and `agy` workers as background shell jobs in the worktree, saving PID, start identity, and output and exit-status paths. Poll `wait <run-id> --timeout 30`, reconcile questions, `done` reports, and exits, then `ack` the cursor. Record `exited` only with a confirmed code. Without host notification, completion starts no turn.

Background shell job survival in the Cursor editor agent is unverified.

Keep the turn active while workers run if possible. If a Grok Build turn ends, save its session ID (`grok sessions list` shows recent ones) and resume it naming the Run ID and absolute DB path. In Cursor, reopen the saved Agent chat.

```sh
grok --cwd "$repo" --resume "$session_id"
```

On restart, check `status`, verify workers by saved PID and start identity, and read their output and exit-status files. Keep the slot reserved while liveness is unknown.

## Cursor worker

Use worker type `cursor` with the official `grok` binary on the coordinator's PATH, signed in via `grok login`. Finish legacy Cursor turns with their original launcher before updating; Grok Build can't resume Cursor CLI session IDs, so use a fresh Dispatch.

Review the worktree's Grok configuration and hooks before authorizing launch. Put approved commands in `.grok/config.toml` at the worktree root and add `/.grok/config.toml` to the Git common directory's `info/exclude`. Keep the `done --evidence-file` file at an excluded worktree path.

```toml
[permission]
allow = [
  "Bash(/absolute/python /absolute/team_up.py --db /absolute/run.db *)",
  "Bash(git --no-optional-locks status *)",
  "Bash(git --no-pager diff *)",
  "Bash(scripts/verify)",
]
```

Use the brief's exact absolute paths and narrow rules to the Task's commands; a matching deny wins. Grok Build also loads trusted `.claude/settings.json` rules. In the local probe, neither trust nor a `.cursor/cli.json` allow rule approved a shell call.

Run `worker-turn` after `begin` and `worker-reconcile` after exit. The launcher runs this in the worktree; `--trust` loads the reviewed rules, with the CLI's own login and any OS sandbox.

```sh
grok --cwd "$worktree" --trust --permission-mode dontAsk --no-memory \
  --output-format stream-json -p < "$brief_file"
```

Follow-ups add `--resume "$session_id"` before `-p` in the same worktree; the wrapper supplies the ID. An opted-in Codex CLI Run uses the normal [automatic resume procedure](resume.md#정상-미완료-턴-자동-재개).

Grok Build 2.0.6 (945b2101f8a1, public 1.0.97, unified) emitted `system.init` with a UUID `session_id`; `tool_call.started` and `tool_call.completed` shared session and call IDs; the final `result.success` had `is_error: false`. An explicit deny gave `tool_call.function.result.error.rejected: true` despite success and exit 0. A call needing interactive approval gave the same rejection plus `permission required:` when no final result came. An unknown resume ID exited 1 with `Error: No session found with ID:`.

Grok Build 2.0.15 (f5c6f2a85b5a, public 1.0.106, unified) keys each `tool_call` by tool, such as `shellToolCall`, `readToolCall`, or `function`, and puts the outcome in that object's `result`, keyed by variant such as `success` or `spawnError`. A deny rule still gave `result.success` and exit 0, with no `rejected` flag: shell put `Denied by permission policy:` in `spawnError.error`, and the write tool put it in the `error` text. A shell call needing approval gave `spawnError.error` starting `No one can approve this action` and the `permission required:` stderr line, with no final result. The wrapper treats these, `rejected`, `permissionDenied`, and the 2.0.6 flag as `approval-blocked`. A read deny rule gave `error.errorMessage: "Permission denied"`, the same text as an unreadable file, so the wrapper doesn't classify it.

Sessions live in `~/.grok/agent-host/sessions/<uuid>/` or under `GROK_HOME`. Before resume the wrapper checks `session.sqlite`, the `meta.json` worktree, and execution settings: permission rules, remembered grants, sandbox profiles, hooks, and the `GROK_CONFIG_PATH` file. Explicit per-launch trust makes folder trust registry changes harmless. A resumed turn keeps its `session_id` and context. A successful turn with a rejected tool call can't auto-resume.

Tool approvals and OS sandbox are independent; confirm the `workspace` profile permits the external state DB and SQLite sidecars. Inside a sandboxed Codex shell, Grok Build refused its `workspace` profile and exited 1; from an unsandboxed host shell it initialized. [Grok Build sandbox profiles](https://github.com/xai-org/grok-build/blob/main/crates/codegen/xai-grok-pager/docs/user-guide/18-sandbox.md)

Use the Codex or Claude procedure for `review-main` placement.
