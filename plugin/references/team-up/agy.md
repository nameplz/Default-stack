# agy

Saved agy Tasks and Dispatches use the same lifecycle as new agy work. Check existing runtime handles and reconcile confirmed exits before resuming or retrying.

## agy coordinator

Use an interactive agy session started directly by the user in the main checkout of the target repository.

```sh
agy
```

Use the same DB commands as the Claude and Codex hosts. Open the Run with `init`, `run-create`, and `task-create`. Dispatch workers with `reserve`, `begin`, and `started`. Track work with `wait`, `ack`, `status`, `turn-ended`, and `exited`. Finish with `delivered` and `cleanup`.

Use the worker procedures below for Codex, Claude, Grok Build, or agy Tasks. Side sessions and `Agent` with `isolation: worktree` are available only in the Claude desktop app's Code tab.

Launch workers as background shell jobs. Save each worker's execution handle, PID and process start identity, and output and exit-status file paths. Poll with `wait <run-id> --timeout 30` and the saved handles. After each return, reconcile questions, `done` reports, and exits, then pass the returned cursor to `ack`. Record `exited` only after confirming the actual exit code. There is no host notification; worker completion does not start a new coordinator turn.

Keep the coordinator turn active while workers run when possible. If you end the turn, save the coordinator's conversation ID and have the user resume it explicitly.

```sh
agy --conversation "$coordinator_conversation_id"
```

Name the Run ID and absolute DB path when picking up. On restart, check `status`, verify each worker using its saved PID and process start identity, and read its saved output and exit-status files to reconcile reports and confirmed exits. Keep the slot reserved while liveness is unknown.

## agy worker

Create a Task with `--worker agy` and reserve a linked worktree. After `begin`, save the brief to a private file and start `worker-turn` as a coordinator-owned background job from an approved host shell.

```sh
"$python" "$script" --db "$db" worker-turn "$dispatch" --turn "$turn" \
  --host-approved --brief-file "$brief_file"
```

The launcher runs the official `agy` binary from the assigned worktree. It passes the brief as one `-p` argument, closes stdin, and sets `--output-format stream-json` and `--print-timeout 1800s`. It sets `--sandbox --disable-slash-commands --mode accept-edits`, uses `proceed-in-sandbox` for shell commands, and grants state-directory writes with a session-scoped `write_file` rule. It adds the state directory, team-up script directory, and Git common directory with `--add-dir`. Use a worker with verified read-only permissions for [main checkout reviews](review-main.md#review-the-live-patch-in-the-main-checkout).

Run `worker-reconcile "$dispatch" --turn "$turn"` with the same Python, script, and DB prefix to record the runtime and confirmed exit. The wrapper reads `conversation_id` from the `init` event and saves it as the session ID on exit. Check the final result, permission denials, worktree effects, and DB reports before delivery. agy can return code 0 when a tool was denied. Exit 0 is also a normal result when a recovered tool error is followed by `result.status` `SUCCESS`. A recovered tool error is a `step_update` with `step_type` `tool` and `error.type` `TOOL_ERROR` whose message does not contain `permission check failed` or `permission denied`.

Before reusing a conversation ID, require a canonical UUID (`str(uuid.UUID(s)) == s`) and a local file `~/.gemini/antigravity-cli/conversations/<id>.db` or `<id>.pb`. If `conversation_summaries.db` exists, open it read-only with a `file:<db>?mode=ro` SQLite URI and read that conversation's row. Refuse the resume when `killed` is true or `workspace_uris` does not contain the resolved worktree URI. A missing row, `sqlite3.Error`, or a schema mismatch leaves the file check as the only gate.

The resume context hash reads `~/.gemini/antigravity-cli/settings.json` as sorted JSON of these policy keys only: `agentMode`, `allowNonWorkspaceAccess`, `contextWindow`, `customModelsConfig`, `disableSlashCommands`, `enableTerminalSandbox`, `gcp`, `model`, `modelProvider`, `orchestrator`, `permissions`, `sandboxProxy`, `toolPermission`, `useG1Credits`. Broken JSON is an error. The worktree `.gemini/settings.json` stays a raw-text hash. The hash also covers `GEMINI_API_KEY`, `GOOGLE_GEMINI_BASE_URL`, `GOOGLE_APPLICATION_CREDENTIALS`, and `CLOUDSDK_CORE_PROJECT`.

For an answered question or an instruction on a completed Dispatch, confirm the process exited and run `begin` again. Pass the new turn and brief to the same launcher. The launcher uses `--conversation <id>` and repeats all session flags.

| Exit | What to check |
| --- | --- |
| 0 | A structured `SUCCESS` is a normal result, including one after a recovered `TOOL_ERROR`. A permission denial is not. Check the DB reports. |
| 1 | A first turn without a conversation ID counts as a failed start. Confirm the exit before `retry`. An initialization HTTP 429 is a start error. |
| 2 | Check stderr for an invalid flag or argument. |
| 3 | The print deadline elapsed (`print-timeout`). Do not schedule automatic resume. The board keeps the Task on 내 차례 as `출력 시간 초과 · 확인 필요`. |

Check `AGY_ERROR` diagnostics in the saved stderr. The wrapper records both streams. A permission denial, `AGY_ERROR`, a conversation ID mismatch, and `print-timeout` do not schedule automatic resume. Question and completion follow-ups still start with `begin`. On macOS, agy 1.5.20 wrote to the state DB from a linked worktree and resumed the same conversation after an answer. Automatic resume of one normal incomplete turn is supported on a linked worktree. Timeout recovery stays manual and unverified. Usage-limit auto-reservation stays off.
