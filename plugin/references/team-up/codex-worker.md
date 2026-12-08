# Codex worker

Run in a coordinator-owned background job. Save JSONL and exit status separately. On `thread.started`, save `thread_id`, worktree, and handle.

```sh
codex exec --json -C "$worktree" -s workspace-write --add-dir "$state_dir" - < "$brief_file"
```

After exit, verify the saved worktree and branch. Resume the exact thread with both sandbox flags.

```sh
codex exec -C "$worktree" -s workspace-write --add-dir "$state_dir" \
  resume --json "$thread_id" - < "$brief_file"
```

Record `turn.completed` or `turn.failed` with `turn-ended` and the host-confirmed exit code with `exited`. A Task requires `done` in the DB.

For a Dispatch in `turn-ended`, `waiting`, or closed with a completion report, recover a missed ID from `thread.started` in the saved JSONL. Before resuming, set it with `started <dispatch-id> --turn <turn> --session <thread-id>`.
