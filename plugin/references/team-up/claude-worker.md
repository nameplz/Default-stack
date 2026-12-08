# Claude worker

- On a user turn in the Claude desktop app's Code tab, prefer a `start_session` side session in the worktree; store its ID. On a question, confirm the turn is idle before recording the exit and send the follow-up to that session. When the Dispatch ends, verify shutdown via host session state and stop controls before releasing the slot; a preserved session stays idle once team-up's execution ends.
- On a notification or session-message turn there, use `Agent` with `isolation: worktree` (host-returned ID and worktree) or a Codex worker. If the host discards the worktree or can't resume the Agent, report the blocker and confirm shutdown before retrying. Side-session cards then need a user action to start.
- Claude CLI worker: set `python` and `script` to the brief's exact unquoted paths. Build `--allowedTools` from the DB command prefix, `Edit only` paths, and one exact `Bash(<command>)` per `Verify` and `Diff` command; omit edit and diff rules for read-only Tasks. Print mode denies `--evidence "$(cat file)"`, so allow `done <id> --turn <turn> --evidence-file <path>`. With Claude's Bash sandbox on, add the absolute state directory to `sandbox.filesystem.allowWrite` on launch and resume. Save the `session_id`.

In `claude -p`, path-scoped `Edit` rules in `--allowedTools` cover `Edit` and `Write`: `Edit(./src/**)` relative to the worktree, `Edit(//path/to/worktree/src/**)` absolute. [Print-mode allow rules](https://code.claude.com/docs/en/headless#create-a-commit) [File permission patterns](https://code.claude.com/docs/en/permissions#read-and-edit)

For `Edit only: greet.py, test_greet.py` and `Verify: /usr/bin/python3 -m unittest`, one Bash call per line; the last two only for files status marks untracked (`??`):

```sh
/usr/bin/python3 -m unittest
git --no-optional-locks status --short --untracked-files=all -- greet.py test_greet.py
git --no-pager diff --no-ext-diff --no-textconv --binary HEAD -- greet.py test_greet.py
git --no-pager diff --no-index --no-ext-diff --no-textconv --binary -- /dev/null greet.py
git --no-pager diff --no-index --no-ext-diff --no-textconv --binary -- /dev/null test_greet.py
```

Bash or Zsh:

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

Resume in the same worktree with the rules:

```sh
(
  cd "$worktree" || exit
  claude -p --output-format json --resume "$session_id" \
    --allowedTools "${allowed_tools[@]}" -- "$brief"
)
```

Each turn, even on exit 0, check JSON `permission_denials` against DB writes. A blocking denial becomes a question (if unrecorded, read the saved JSON). Keep the JSON in the worker log; fix permissions before resuming.
