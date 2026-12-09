---
name: verify
description: Verify the team-up coordinator and worker CLI in a disposable Git repository. Use for team-up behavior changes, lifecycle regressions, or reports about dispatch, gates, resume, delivery, and cleanup.
---

# Verify team-up

Use `scripts/verify` as the single entry point for verification. CI and every agent run the same command.

```sh
scripts/verify
```

To match the CI Python version, set `VERIFY_PYTHON` (for example, `VERIFY_PYTHON=$(uv python find 3.9) scripts/verify`).

`scripts/verify` runs the 7 repository checks (`compile`, `json`, `manifests`, `version-bump`, `plugin-links`, `no-comments`, `unittest`) and all 19 journeys listed in the [feature map](features/README.md) against the real [team-up CLI](../../../plugin/skills/team-up/scripts/team_up.py) and [coordinator guide](../../../plugin/references/team-up.md).

## How each journey runs

[sandbox.py](scripts/sandbox.py) is the internal helper called by `scripts/verify`. For each journey, `scripts/verify`:

1. Creates a fresh disposable Git repository at the current revision's first parent, adds a linked worktree on branch `worker`, and runs `init` with an absolute `--db` inside the sandbox.
2. Runs `doctor` to verify the CLI source hash, Python and SQLite version, Git common directory, linked worktree, database identity, schema version, and integrity.
3. Drives the journey as separate coordinator and worker CLI subprocesses and requires `verdict.json` to report `"verdict": "PASS"`.
4. Deletes the disposable repository, linked worktree, and DB while preserving the evidence directory printed by `scripts/verify`.

The board and PR follow-up journeys use a local fake `gh` on the sandbox PATH. The [Grok Build worker journey](features/grok-live.md) uses a local fake `grok` on the sandbox PATH so it runs with no real `grok` CLI installed. The migration journeys (`migration-v6` through `migration-v9`) create historical DBs from fetched Git history. `resume-same`, `auto-continue`, and `usage-limits` run their unittest suites and check the JSON evidence written for each case.

## Evidence

`scripts/verify` prints the evidence root directory under `/tmp/verify-team-up-evidence.*` and saves one subdirectory per journey:

- `commands.jsonl` records each command, working directory, stdout, stderr, and exit code.
- `status.json`, `events.json`, and `messages.json` show the CLI's final view and stored effects.
- `git-state.json` records worktree placement, branch refs, and file status. Review and delivery journeys also save the Git patches.
- `verdict.json` shows the checks that determined the outcome. See each recipe in [features/README.md](features/README.md) for its extra JSON, text, and HTML artifacts.
- `cleanup.json` confirms the disposable sandbox was removed while evidence survived.
