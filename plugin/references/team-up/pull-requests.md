# Follow up on pull requests

1. After delivery, register the PR with `pr-open <dispatch-id> --number <number>`. Default is `hold`. Use `--policy manual` for user merges. Matching globs in the coordinator checkout's `.github/merge-policy` force `hold` (one glob per line, `#` comments).
2. `wait <run-id> --sync-prs 15` polls GitHub. Failed checks and conflicts wake the coordinator. Read other PR events on wake or timeout. GitHub's merged state unblocks merge dependencies.
3. For follow-up on an open PR, queue `instruct` on the same Dispatch. For an armed PR, first run `gh pr merge <number> --disable-auto`, then `pr-sync <run-id>`. After exit and slot release, call `begin`, resume the session, and publish the reviewed fix. After three fix rounds, hand off to the user (내 차례).
4. With explicit user approval, create a PR-specific gate such as `merge-pr-<number>`. Run `gate <run-id> <name> --decision approve`, then `pr-policy <task-id> auto --gate <name>`. Check that the target branch requires `verify` before `pr-arm <task-id>`. To change policy, use `pr-policy <task-id> hold` or `manual`. Never merge with `--admin`.

For an armed PR, `pr-policy <task-id> hold` or `manual` first runs `gh pr merge <number> --disable-auto` and reports its result on stderr. On failure, it exits 1 and retains policy and `auto_merge`. If only `gh pr view` fails, it saves the policy with auto-merge off, reports the error on stderr, and exits 0.

GitHub can merge an armed PR between polls. If others can push, protect paths that require approval. Disabling auto-merge leaves queued PRs in the queue. Use `hold` for merge queues unless GitHub enforces the same policy.
