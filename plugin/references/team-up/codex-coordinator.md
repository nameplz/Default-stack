# Codex coordinator

Start an interactive Codex CLI session in the target repository. Use the absolute directory that will hold the Run DB as `state_dir`.

```sh
codex -C "$repo" -s workspace-write --add-dir "$state_dir" -a on-request
```

Use the same DB commands as the Claude hosts. Open the Run with `init`, `run-create`, and `task-create`. Dispatch workers with `reserve`, `begin`, and `started`. Track work with `wait`, `ack`, `status`, `turn-ended`, and `exited`. Finish with `delivered` and `cleanup`.

The coordinator's `workspace-write` sandbox protects the Git directory and blocks network access. Use the `on-request` approval prompt to run Git metadata writes outside the sandbox, including `git worktree add`, `git worktree remove`, staging, and commits. Request the same escalation for `codex exec` and `claude -p` launches and resumes. A worker launched inside the coordinator's sandbox inherits its restrictions and can fail on authentication, network access, or session writes.

Use the [Codex worker commands](codex-worker.md#codex-worker) with `-s workspace-write --add-dir "$state_dir"`. For Claude workers, use the [Claude CLI commands](claude-worker.md#claude-worker) with `--output-format json` and the Task's `--allowedTools` rules. Resume Claude with its saved session ID and check `permission_denials` after each turn. Side sessions and `Agent` with `isolation: worktree` are available only in the Claude desktop app's Code tab.

Start each worker with a short yield in the unified shell tool `exec_command` and save its session handle. Save the worker PID and its process start identity, plus the paths to its output and exit-status files. Poll each handle with an empty `write_stdin` call. Alternate polling with `wait <run-id> --timeout 30` during the active turn. After each return, reconcile questions, `done` reports, and exits, then pass the returned cursor to `ack`. While you have the handle, record `exited` only after it reports the actual exit code. Worker completion does not start a new Codex coordinator turn.

Keep the coordinator turn active until running workers exit when possible. If you must end the turn, save the coordinator's thread ID. Resume that exact thread with the same repository, sandbox, state directory, and approval flags.

```sh
codex resume -C "$repo" -s workspace-write --add-dir "$state_dir" -a on-request \
  "$coordinator_thread_id" "Pick up Run $run_id using DB $db"
```

Pass the absolute DB path in the prompt. Use the saved thread ID every time and avoid `--last`. Treat shell-session handles as unavailable after a coordinator restart. Check `status` and verify each worker using its saved PID and process start identity. Read its saved output and exit-status files to reconcile reports and confirmed exits. Keep the slot reserved while liveness is unknown.
