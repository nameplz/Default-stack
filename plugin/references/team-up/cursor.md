# Cursor and Grok Build

## Cursor coordinator

Use the Cursor editor Agent chat or start interactive Grok Build with `grok --cwd "$repo"` in the target repository.

Use the same DB commands as the Claude, Codex, and agy hosts. Open the Run with `init`, `run-create`, and `task-create`. Dispatch workers with `reserve` and `begin`. Launch `cursor` with `worker-turn` and use `worker-reconcile` to record its session and exit. Use `started`, `turn-ended`, and `exited` for workers managed without the wrapper. Track work with `wait`, `ack`, and `status`. Finish with `delivered` and `cleanup`.

Launch `claude`, `codex`, `cursor`, and `agy` workers as background shell jobs in the prepared worktree. Save each worker's PID and process start identity, and the paths of its output and exit-status files. Poll with `wait <run-id> --timeout 30`. After each return, reconcile questions, `done` reports, and exits, then pass the returned cursor to `ack`. Record `exited` only after confirming the actual exit code. There is no host notification. Worker completion does not start a new coordinator turn.

Background shell job survival in the Cursor editor agent is unverified.

Keep the coordinator turn active while workers run when possible. If you end a Grok Build turn, save its session ID. In the target repository, `grok sessions list` lists recent sessions. Resume the coordinator session and name the Run ID and absolute DB path. In the Cursor editor, reopen the saved Agent chat.

```sh
grok --cwd "$repo" --resume "$session_id"
```

On restart, check `status`, verify each worker using its saved PID and process start identity, and read its saved output and exit-status files. Keep the slot reserved while liveness is unknown.

## Cursor worker

Use `cursor` as the Task's worker type and install the official `grok` binary on the coordinator's PATH. Sign in with `grok login`. Finish any active legacy Cursor turns with their original launcher before updating. Existing Cursor CLI session IDs cannot be resumed by Grok Build. Use a fresh Dispatch for the Task.

Review the prepared worktree's Grok configuration and hooks before authorizing its launch. Add the worker's approved commands to `.grok/config.toml` at the worktree root. Keep per-Dispatch rules out of the patch with `/.grok/config.toml` in the Git common directory's `info/exclude`. Keep the evidence file in the worktree at an excluded path for `done --evidence-file`.

```toml
[permission]
allow = [
  "Bash(/absolute/python /absolute/team_up.py --db /absolute/run.db *)",
  "Bash(git --no-optional-locks status *)",
  "Bash(git --no-pager diff *)",
  "Bash(scripts/verify)",
]
```

Use the exact absolute Python, script, and DB paths from the worker brief. Narrow the allow rules to the approved commands for the Task. A matching deny rule takes precedence. Grok Build also loads trusted `.claude/settings.json` permission rules. In the local probe, neither trust nor an allow rule in `.cursor/cli.json` approved a shell call.

Run `worker-turn` after `begin` and use `worker-reconcile` after the shell job exits. The launcher uses the following invocation in the assigned worktree. `--trust` loads the reviewed project rules. The CLI uses its own login and applies any configured OS sandbox.

```sh
grok --cwd "$worktree" --trust --permission-mode dontAsk --no-memory \
  --output-format stream-json -p < "$brief_file"
```

For a follow-up use the same worktree and add `--resume "$session_id"` before `-p`. The wrapper supplies the saved session ID. Use the normal [automatic resume procedure](resume.md#정상-미완료-턴-자동-재개) for an opted-in Codex CLI Run.

Grok Build 2.0.6 (945b2101f8a1, public 1.0.97, unified) emitted `system.init` with a UUID in `session_id`. `tool_call.started` and `tool_call.completed` carried the same session and call IDs. The final `result.success` had `is_error: false`. An explicit deny produced `tool_call.function.result.error.rejected: true` even when the CLI ended with a successful result and exit 0. A call requiring interactive approval produced the same rejection and a `permission required:` diagnostic when no final result was emitted. An unknown resume ID failed with exit 1 and `Error: No session found with ID:`.

The saved session state is under `~/.grok/agent-host/sessions/<uuid>/` or the equivalent directory under `GROK_HOME`. The wrapper checks `session.sqlite` and the worktree in `meta.json` before resume. It also checks the execution settings, including permission rules, remembered grants, sandbox profiles, hook definitions, and the file named by `GROK_CONFIG_PATH`. Each launch explicitly trusts the reviewed worktree, so changes to the shared folder trust registry do not invalidate an otherwise identical launch. A resumed turn keeps the original `session_id` and prior context. A successful turn with a rejected tool call cannot auto-resume.

Tool approvals and OS sandbox policy apply independently. The `workspace` sandbox applies filesystem restrictions, so check that the approved profile permits the external state DB and its SQLite sidecar files before launching. Under a Codex shell that already had an OS sandbox, Grok Build refused to apply its own `workspace` profile and exited 1. The same profile initialized from a host shell outside that sandbox. [Grok Build sandbox profiles](https://github.com/xai-org/grok-build/blob/main/crates/codegen/xai-grok-pager/docs/user-guide/18-sandbox.md)

Use the Codex or Claude procedure for `review-main` placement.
