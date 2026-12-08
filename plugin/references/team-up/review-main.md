# Review the live patch in the main checkout

Reserve a read-only Task with `reserve <run-id> --task <task-id> --review-main --worktree "$review_checkout" --branch "$review_branch"` (primary checkout's absolute physical path, current branch). Keep the absolute DB, brief, and logs in a dedicated `state_dir` outside any checkout or Git directory.

CLI workers only; Codex coordinators escalate the commands below unchanged. The brief gives `git -C "$review_checkout" --no-optional-locks status --short --untracked-files=all` and `git -C "$review_checkout" --no-pager diff --no-ext-diff --no-textconv --binary HEAD` (concrete paths): read live files, report `changed_code: false`, `record` blocking questions, reuse the session ID.

Codex CLI 0.170.0: both launches need a profile with read access plus state-directory SQLite writes (incl. WAL, shared memory); `read-only` blocks them. Run from the state directory to skip checkout project config. [Codex permission profiles](https://github.com/openai/codex/blob/rust-v0.170.0/codex-rs/core/src/config/permissions.rs)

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

Claude Code 2.1.330: inline Bash sandbox with `denyWrite` on checkout and Git common directory, `allowWrite` on state; Bash and read tools only, no MCP. Paths must be shell-safe, matching the brief; the host needs the sandbox. [Claude Bash sandbox settings](https://code.claude.com/docs/en/sandboxing)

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

Resumes keep the sandbox; lacking it or tool permissions, stop and report. Allow rules don't bound checkout writes (a later `--db` matches); only the sandbox does. Check reported commands and exit codes in Codex JSONL or Claude tool logs. Compare status and patch around delivery, deliver findings and evidence, record `delivered`. `cleanup` skips the main checkout.
