# Run a Grok Build worker on the host

Use an approved host shell with the official `grok` CLI on PATH and its own login. The journey runs three headless calls in a disposable linked worktree. It uses the team-up source CLI and a separate DB.

```sh
helper=.claude/skills/verify/scripts/sandbox.py
evidence=$(mktemp -d /tmp/verify-team-up-grok.XXXXXX)
sandbox=$("$helper" launch "$evidence" --live-grok)
"$helper" doctor "$sandbox"
"$helper" drive "$sandbox" grok-live
"$helper" cleanup "$sandbox"
```

1. Require exit 0 from doctor. The worker Task uses `--worker cursor` and its Run uses `--auto-continue`.
2. The first turn runs a narrowly approved shell command to write a heartbeat to the external DB. Require exit 0, `result.success`, and a due automatic resume after `worker-reconcile`.
3. Claim the due reservation after the side-effect check. Require the same session UUID and the marker from the first turn. Require the second incomplete exit to close without another reservation.
4. Launch another Task with an explicit `Bash` deny rule in `.grok/config.toml`. Require `approval-blocked`, no marker file, and no due resume.
5. Keep `grok-live.json`, `commands.jsonl`, and `verdict.json` after cleanup. The report records the Grok version, session continuity, event types, wrapper command exits, and child exit codes. Keep raw worker streams in the private disposable directory. Store no prompts, credentials, or claim tokens in shared fixtures.

An explicit denial can leave child exit 0 and `result.success`. Check the wrapper's `approval-blocked` classification. Grok Build 2.0.6 flagged it at `tool_call.function.result.error.rejected`; 2.0.15 reports `Denied by permission policy:` in `tool_call.shellToolCall.result.spawnError.error`. If the host denies the requested launch or sandbox profile, record the exact error.
