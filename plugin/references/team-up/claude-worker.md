# Claude worker

- On a user turn in the Claude desktop app's Code tab, prefer the host's `start_session` side session in the prepared worktree. Store its session ID. On a question, confirm that the current turn is idle before recording its exit and keep the session open for the answer. Send the follow-up to that exact session. When the Dispatch finishes, use the host's session state and stop controls to verify shutdown before releasing the slot. For a preserved session, confirm that team-up's execution has ended and leave the idle session open.
- On a notification or session-message turn in the Claude desktop app's Code tab, use `Agent` with `isolation: worktree` or start a Codex worker for a compatible Task. Use the host-returned Agent ID and worktree. If the host discards a worktree or offers no way to resume the same Agent, report that blocker and confirm shutdown before considering a retry. On these turns a desktop side-session card needs a user action to start.
- For a Claude CLI worker, set `python` and `script` to the exact unquoted paths in the brief. Build the `--allowedTools` list from the worker's DB command prefix, the Task's `Edit only` paths, and its `Verify` and `Diff` commands. Add one exact `Bash(<command>)` rule for each supplied command under `Verify` and `Diff`. Claude print mode denies `--evidence "$(cat file)"`; give Claude workers `done <id> --turn <turn> --evidence-file <path>` and allow that exact command prefix. Leave out edit and diff rules for read-only Tasks. If Claude's Bash sandbox is enabled, include the absolute state directory in `sandbox.filesystem.allowWrite` on launch and resume. Save the returned `session_id`.

In `claude -p`, `--allowedTools` accepts path-scoped `Edit` rules that cover both `Edit` and `Write`. Use paths relative to the worker's worktree, such as `Edit(./src/**)`. For an absolute path, use `Edit(//path/to/worktree/src/**)`. [Print-mode allow rules](https://code.claude.com/docs/en/headless#create-a-commit) [File permission patterns](https://code.claude.com/docs/en/permissions#read-and-edit)

For a Task with `Edit only: greet.py, test_greet.py` and `Verify: /usr/bin/python3 -m unittest`, give the worker the commands below. Each line is a separate Bash call. Run the last two commands only for the respective files listed as untracked (`??`) by status.

```sh
/usr/bin/python3 -m unittest
git --no-optional-locks status --short --untracked-files=all -- greet.py test_greet.py
git --no-pager diff --no-ext-diff --no-textconv --binary HEAD -- greet.py test_greet.py
git --no-pager diff --no-index --no-ext-diff --no-textconv --binary -- /dev/null greet.py
git --no-pager diff --no-index --no-ext-diff --no-textconv --binary -- /dev/null test_greet.py
```

Use these rules in Bash or Zsh.

```sh
allowed_tools=(
  "Bash($python $script:*)"
  "Edit(./greet.py)"
  "Edit(./test_greet.py)"
  "Bash(/usr/bin/python3 -m unittest)"
  "Bash(git --no-optional-locks status --short --untracked-files=all -- greet.py test_greet.py)"
  "Bash(git --no-pager diff --no-ext-diff --no-textconv --binary HEAD -- greet.py test_greet.py)"
  "Bash(git --no-pager diff --no-index --no-ext-diff --no-textconv --binary -- /dev/null greet.py)"
  "Bash(git --no-pager diff --no-index --no-ext-diff --no-textconv --binary -- /dev/null test_greet.py)"
)
(
  cd "$worktree" || exit
  claude -p --output-format json \
    --allowedTools "${allowed_tools[@]}" -- "$brief"
)
```

Resume in the same worktree. Reapply the rules for the follow-up brief.

```sh
(
  cd "$worktree" || exit
  claude -p --output-format json --resume "$session_id" \
    --allowedTools "${allowed_tools[@]}" -- "$brief"
)
```

After each turn, the coordinator must check JSON `permission_denials` and the corresponding DB writes, even if Claude exits with code 0. A denial that blocks the Task becomes a worker question. If the denial also prevents the worker from recording its question, use the saved JSON to identify the blocker. Preserve the JSON output in the worker log and resolve the permission issue before resuming.
