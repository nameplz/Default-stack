---
name: team-up
description: Run Claude, Codex, Grok Build, and agy workers in Git worktrees, or read-only main checkout reviews. User-invoked only.
disable-model-invocation: true
---

# team-up

Follow [core](../../references/team-up.md); [Identify the host](../../references/team-up.md#identify-the-host-and-open-the-run) covers hosts, per-Task `--model`/`--effort`, v9 migration. After one `init`, switch coordinator and worker CLIs together. Workers: [`cursor`](../../references/team-up/cursor.md#cursor-worker), [agy](../../references/team-up/agy.md#agy-worker).

Same-session resume defaults to manual. With user consent, an active Codex CLI coordinator can use `run-create --auto-continue` for one normal incomplete turn (Codex `exec`, Claude CLI and Grok Build `stream-json`, agy print). Usage-limit auto-reservation is off. [Manual resume](../../references/team-up/resume.md#codex-워커의-수동-재개), [automatic resume](../../references/team-up/resume.md#정상-미완료-턴-자동-재개), [usage limits](../../references/team-up/usage-limits.md#워커-사용-한도).

Always read the core `team-up.md`. Read a file under `references/team-up/` only when it applies.

- [codex-coordinator.md](../../references/team-up/codex-coordinator.md): Codex CLI coordinator
- [agy.md](../../references/team-up/agy.md): agy coordinator, Tasks
- [cursor.md](../../references/team-up/cursor.md): Cursor/Grok Build coordinator, `cursor` Tasks
- [claude-worker.md](../../references/team-up/claude-worker.md): `claude` Tasks
- [codex-worker.md](../../references/team-up/codex-worker.md): `codex` Tasks
- [resume.md](../../references/team-up/resume.md): resume, `--auto-continue`
- [usage-limits.md](../../references/team-up/usage-limits.md): usage limits
- [review-main.md](../../references/team-up/review-main.md): main checkout review
- [pull-requests.md](../../references/team-up/pull-requests.md): PRs
- [schema-migration.md](../../references/team-up/schema-migration.md): v3-v8 DB
