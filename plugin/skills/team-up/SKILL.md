---
name: team-up
description: Coordinate Claude, Codex, Grok Build, and agy workers in local Git worktrees or assign read-only reviews of the main checkout. Run only when the user invokes it.
disable-model-invocation: true
---

# team-up

Read and follow [the coordinator procedure](../../references/team-up.md). [Identify the host](../../references/team-up.md#identify-the-host-and-open-the-run) lists the supported hosts, optional per-Task `--model` and `--effort` flags, and the schema v9 migration. Run `init` once, then switch the coordinator and worker CLIs together. For `cursor` Tasks, follow the [Grok Build worker procedure](../../references/team-up/cursor.md#cursor-worker). For Antigravity Tasks, follow the [agy worker procedure](../../references/team-up/agy.md#agy-worker).

Same-session resume stays manual unless the user agrees. Only an active Codex CLI coordinator runs `run-create --auto-continue`. That flag resumes one normal incomplete turn for Codex `exec`, Claude CLI `stream-json`, Grok Build `stream-json`, and agy print. No worker has confirmed usage-limit auto-reservation enabled. Follow [manual resume](../../references/team-up/resume.md#codex-워커의-수동-재개), [automatic resume](../../references/team-up/resume.md#정상-미완료-턴-자동-재개), and [worker usage limits](../../references/team-up/usage-limits.md#워커-사용-한도).

Always read the core `team-up.md`. Read a file under `references/team-up/` only when it applies:

- [codex-coordinator.md](../../references/team-up/codex-coordinator.md): Codex CLI coordinator
- [agy.md](../../references/team-up/agy.md): agy coordinator or agy Tasks
- [cursor.md](../../references/team-up/cursor.md): Cursor or Grok Build coordinator, or `cursor` Tasks
- [claude-worker.md](../../references/team-up/claude-worker.md): `claude` Tasks
- [codex-worker.md](../../references/team-up/codex-worker.md): `codex` Tasks
- [resume.md](../../references/team-up/resume.md): same-session resume or `--auto-continue`
- [usage-limits.md](../../references/team-up/usage-limits.md): worker usage limits
- [review-main.md](../../references/team-up/review-main.md): main checkout review Tasks
- [pull-requests.md](../../references/team-up/pull-requests.md): PR follow-up
- [schema-migration.md](../../references/team-up/schema-migration.md): existing v3-v8 DB
