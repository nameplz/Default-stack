---
name: team-up
description: Coordinate Claude, Codex, Grok Build, and agy workers in local Git worktrees or assign read-only reviews of the main checkout. Run only when the user invokes it.
disable-model-invocation: true
---

# team-up

Read and follow [the coordinator procedure](../../references/team-up.md). [Identify the host](../../references/team-up.md#identify-the-host-and-open-the-run) lists the supported hosts, optional per-Task `--model` and `--effort` flags, and the schema v9 migration. Run `init` once, then switch the coordinator and worker CLIs together. For `cursor` Tasks, follow the [Grok Build worker procedure](../../references/team-up.md#cursor-worker). For Antigravity Tasks, follow the [agy worker procedure](../../references/team-up.md#agy-worker).

Same-session resume stays manual unless the user agrees. Only an active Codex CLI coordinator runs `run-create --auto-continue`. That flag resumes one normal incomplete turn for Codex `exec`, Claude CLI `stream-json`, Grok Build `stream-json`, and agy print. No worker has confirmed usage-limit auto-reservation enabled. Follow [manual resume](../../references/team-up.md#codex-워커의-수동-재개), [automatic resume](../../references/team-up.md#정상-미완료-턴-자동-재개), and [worker usage limits](../../references/team-up.md#워커-사용-한도).
