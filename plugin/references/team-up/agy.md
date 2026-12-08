# agy

Saved agy Tasks and Dispatches share the new-work lifecycle; reconcile handles and confirmed exits before resume or retry.

## agy coordinator

Use a user-started interactive agy session in the target repository's main checkout.

```sh
agy
```

DB commands match the Claude and Codex hosts: `init`, `run-create`, `task-create`; `reserve`, `begin`, `started`; `wait`, `ack`, `status`, `turn-ended`, `exited`; `delivered`, `cleanup`.

Codex, Claude, Grok Build, and agy Tasks all work. Side sessions and `Agent` with `isolation: worktree` exist only in the Claude desktop app's Code tab.

Run workers as background shell jobs, saving handle, PID, start identity, and output and exit-status paths. Poll `wait <run-id> --timeout 30` and the handles, reconcile questions, `done` reports, and exits, then `ack` the cursor. Record `exited` only with a confirmed code. Without host notification, completion starts no turn.

Keep the turn active while workers run if possible; else save the conversation ID for user resume.

```sh
agy --conversation "$coordinator_conversation_id"
```

Picking up, name the Run ID and absolute DB path. On restart, check `status`, verify workers by saved PID and start identity, and reconcile from their output and exit-status files. Keep the slot reserved while liveness is unknown.

## agy worker

Create a Task with `--worker agy` in a linked worktree. After `begin`, save the brief to a private file and start `worker-turn` as a coordinator-owned background job from an approved host shell.

```sh
"$python" "$script" --db "$db" worker-turn "$dispatch" --turn "$turn" \
  --host-approved --brief-file "$brief_file"
```

The launcher runs the official `agy` in the worktree: brief as one `-p` argument, stdin closed, `--output-format stream-json --print-timeout 1800s --sandbox --disable-slash-commands --mode accept-edits`, shell via `proceed-in-sandbox`, a session-scoped `write_file` rule for the state directory, and `--add-dir` for the state, team-up script, and Git common directories. [Main checkout reviews](review-main.md#review-the-live-patch-in-the-main-checkout) need a worker with verified read-only permissions.

`worker-reconcile "$dispatch" --turn "$turn"` (same prefix) records the runtime and confirmed exit, saving `conversation_id` from the `init` event as the session ID. Before delivery check the result, permission denials, worktree effects, and DB reports: agy can exit 0 after a denied tool. Exit 0 is normal when `result.status` `SUCCESS` follows a recovered tool error: a `step_update` with `step_type` `tool` and `error.type` `TOOL_ERROR` whose message lacks `permission check failed` and `permission denied`.

To reuse a conversation ID, require a canonical UUID (`str(uuid.UUID(s)) == s`) and `~/.gemini/antigravity-cli/conversations/<id>.db` or `<id>.pb`. If `conversation_summaries.db` exists, read its row via `file:<db>?mode=ro` and refuse when `killed` is true or `workspace_uris` lacks the resolved worktree URI. A missing row, `sqlite3.Error`, or schema mismatch leaves only the file check.

The resume context hash takes sorted JSON of these `~/.gemini/antigravity-cli/settings.json` keys: `agentMode`, `allowNonWorkspaceAccess`, `contextWindow`, `customModelsConfig`, `disableSlashCommands`, `enableTerminalSandbox`, `gcp`, `model`, `modelProvider`, `orchestrator`, `permissions`, `sandboxProxy`, `toolPermission`, `useG1Credits` (broken JSON errors), raw worktree `.gemini/settings.json`, and `GEMINI_API_KEY`, `GOOGLE_GEMINI_BASE_URL`, `GOOGLE_APPLICATION_CREDENTIALS`, `CLOUDSDK_CORE_PROJECT`.

For an answer or a completed-Dispatch instruction, confirm the exit, `begin` again, and pass the new turn and brief to the launcher, which adds `--conversation <id>` with all session flags.

| Exit | What to check |
| --- | --- |
| 0 | Structured `SUCCESS` is normal, even after a recovered `TOOL_ERROR`; a permission denial is not. Check DB. |
| 1 | A first turn without a conversation ID, or an init HTTP 429, is a failed start. Confirm the exit before `retry`. |
| 2 | Check stderr for an invalid flag or argument. |
| 3 | `print-timeout` elapsed; no automatic resume. The board keeps the Task on 내 차례 as `출력 시간 초과 · 확인 필요`. |

Check saved stderr (both streams recorded) for `AGY_ERROR`. Denials, `AGY_ERROR`, conversation ID mismatch, and `print-timeout` never auto-resume; follow-ups still start with `begin`. On macOS agy 1.5.20 wrote the state DB from a linked worktree and resumed after an answer; one normal incomplete turn auto-resumes there. Timeout recovery is manual and unverified; usage-limit auto-reservation is off.
