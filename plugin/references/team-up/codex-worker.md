# Codex worker

From a coordinator-owned background job, run the command below. Save the JSONL stream and the exit status separately. Read `thread.started` as the stream arrives and save its `thread_id` with the worktree and execution handle.

```sh
codex exec --json -C "$worktree" -s workspace-write --add-dir "$state_dir" - < "$brief_file"
```

For a follow-up, wait for the current process to exit and verify the recorded worktree and branch. Use the exact saved thread ID. Reapply both sandbox flags.

```sh
codex exec -C "$worktree" -s workspace-write --add-dir "$state_dir" \
  resume --json "$thread_id" - < "$brief_file"
```

Record `turn.completed` or `turn.failed` with `turn-ended` when observed. After the host confirms process exit, call `exited` with the actual exit code. Check the DB for a `done` report before treating the Task as complete.

If you missed the thread ID and the Dispatch is `turn-ended`, `waiting`, or closed with a completion report, read `thread.started` from the saved JSONL. Fill the missing ID for the current turn with `started <dispatch-id> --turn <turn> --session <thread-id>` before resuming.
