# Run a Grok Build worker fixture

Run `scripts/verify` to execute the `grok-live` journey. It puts a local fake `grok` script on the sandbox PATH and isolates `HOME` and `GROK_HOME` inside the disposable sandbox, so it runs in CI with no real `grok` CLI installed.

1. The worker Task uses `--worker cursor` and its Run uses `--auto-continue`.
2. The first turn runs the approved heartbeat command to write a heartbeat to the external DB. Require exit 0, `result.success`, and a due automatic resume after `worker-reconcile`.
3. Claim the due reservation after the side-effect check. Require the same session UUID and the context marker from the first turn. Require the second incomplete exit to close without another reservation.
4. Launch another Task with an explicit `Bash` deny rule in `.grok/config.toml`. Require `approval-blocked`, no marker file, and no due resume.
5. Keep `grok-live.json`, `commands.jsonl`, and `verdict.json` after cleanup. The report records the fixture Grok version, session continuity, event types, wrapper command exits, and child exit codes.

An explicit denial can leave child exit 0 and `result.success`. The wrapper classifies it as `approval-blocked` when `tool_call.shellToolCall.result.spawnError.error` reports `Denied by permission policy:`.
