# Codex coordinator

Start an interactive Codex CLI session in the target repository; `state_dir` is the Run DB's absolute directory.

```sh
codex -C "$repo" -s workspace-write --add-dir "$state_dir" -a on-request
```

DB commands match the Claude hosts: open with `init`, `run-create`, `task-create`; dispatch with `reserve`, `begin`, `started`; track with `wait`, `ack`, `status`, `turn-ended`, `exited`; finish with `delivered` and `cleanup`.

`workspace-write` protects the Git directory and blocks network. Escalate via `on-request` for Git metadata writes (`git worktree add`, `git worktree remove`, staging, commits) and `codex exec` and `claude -p` launches and resumes; a worker inside the sandbox inherits it and can fail on auth, network, or session writes.

Use [Codex worker commands](codex-worker.md#codex-worker) with `-s workspace-write --add-dir "$state_dir"` and [Claude CLI commands](claude-worker.md#claude-worker) with `--output-format json` and the Task's `--allowedTools`; resume Claude by session ID and check `permission_denials` each turn. Side sessions and `Agent` with `isolation: worktree` exist only in the Claude desktop app's Code tab.

Start each worker with a short yield in `exec_command` and save its session handle, PID, process start identity, and output and exit-status file paths. Poll handles with an empty `write_stdin`, alternating with `wait <run-id> --timeout 30`. After each return, reconcile questions, `done` reports, and exits, then pass the cursor to `ack`. Record `exited` only after the handle reports the actual exit code. Worker completion starts no coordinator turn.

Keep the turn active until workers exit if possible; otherwise save the thread ID and resume that exact thread with the same flags.

```sh
codex resume -C "$repo" -s workspace-write --add-dir "$state_dir" -a on-request \
  "$coordinator_thread_id" "Pick up Run $run_id using DB $db"
```

Pass the absolute DB path in the prompt and always use the saved thread ID, never `--last`. After a restart shell handles are gone: check `status`, verify each worker by saved PID and process start identity, and read its output and exit-status files to reconcile reports and exits. Keep the slot reserved while liveness is unknown.
