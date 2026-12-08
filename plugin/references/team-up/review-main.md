# Review the live patch in the main checkout

Reserve a read-only Task with `reserve <run-id> --task <task-id> --review-main --worktree "$review_checkout" --branch "$review_branch"`. Use the primary checkout's absolute physical path and current branch. Set `state_dir` to a dedicated directory outside any Git checkout, with no overlap with the review checkout or its Git directory. Use an absolute DB path in that directory and save the brief and worker logs there.

Use CLI workers for this placement on every coordinator host. From a Codex coordinator, request escalation for the launch and resume commands below with their review permissions intact. Give the worker `git -C "$review_checkout" --no-optional-locks status --short --untracked-files=all` and `git -C "$review_checkout" --no-pager diff --no-ext-diff --no-textconv --binary HEAD` with concrete paths in the brief. Tell the worker to read the live files and report findings with `changed_code: false`. Use `record` for a blocking question and the same session ID for the next turn.

For Codex CLI 0.170.0, set a permission profile on both launches. It grants read access and gives SQLite write access to the state directory, including its WAL and shared-memory files. The built-in `read-only` mode blocks the DB write. Start Codex from the state directory so it does not load the review checkout's project configuration. [Codex permission profiles](https://github.com/openai/codex/blob/rust-v0.170.0/codex-rs/core/src/config/permissions.rs)

```sh
review_profile=$("$python" -c '
import json, sys
state_dir = json.dumps(sys.argv[1], ensure_ascii=False)
print("permissions.team-up-review.filesystem={\":root\"=\"read\", " + state_dir + "=\"write\"}")
' "$state_dir")
codex_review=(
  --ignore-user-config --ignore-rules --skip-git-repo-check -C "$state_dir"
  -c 'approval_policy="never"'
  -c 'default_permissions="team-up-review"'
  -c "$review_profile"
)
codex exec "${codex_review[@]}" --json - < "$brief_file"
codex exec "${codex_review[@]}" resume --json "$thread_id" - < "$brief_file"
```

For Claude Code 2.1.330, supply the Bash sandbox settings inline. Use `denyWrite` for the checkout and Git common directory and `allowWrite` for the state directory. Limit built-in tools to Bash and file reads and load no MCP servers. The example assumes shell-safe paths in the Bash allow rules. Use the same shell-safe path spelling in the brief. The Bash sandbox must be available on the host. [Claude Bash sandbox settings](https://code.claude.com/docs/en/sandboxing)

```sh
review_git_dir=$(git -C "$review_checkout" rev-parse --path-format=absolute --git-common-dir)
review_settings=$("$python" -c '
import json, sys
print(json.dumps({"sandbox": {
    "enabled": True, "failIfUnavailable": True, "allowUnsandboxedCommands": False,
    "autoAllowBashIfSandboxed": False,
    "filesystem": {"denyWrite": sys.argv[1:3], "allowWrite": [sys.argv[3]]},
}}))
' "$review_checkout" "$review_git_dir" "$state_dir")
claude_review=(
  -p --output-format json --restricted --tools 'Bash,Read,Glob,Grep'
  --permission-mode dontAsk --setting-sources '' --settings "$review_settings" --strict-mcp-config
  --allowedTools
  "Bash($python $script --db $db:*)"
  "Bash(git -C $review_checkout --no-optional-locks status --short --untracked-files=all)"
  "Bash(git -C $review_checkout --no-pager diff --no-ext-diff --no-textconv --binary HEAD)"
)
(
  cd "$review_checkout" || exit
  claude "${claude_review[@]}" -- "$brief"
)
(
  cd "$review_checkout" || exit
  claude --resume "$session_id" "${claude_review[@]}" -- "$brief"
)
```

Use the same sandbox rules for each resumed turn. If the required sandbox or tool permissions are unavailable, stop the review and report the blocker. The Bash allow rules are not a write boundary: a later `--db` argument matches the DB rule, so only the sandbox keeps writes out of the checkout. Treat a worker's report of what it ran as unverified and check the command and exit code in the Codex JSONL or the Claude tool log. Compare the working-tree status and patch around delivery. Deliver the findings and verification evidence and record `delivered`. The main checkout is excluded from `cleanup`.
