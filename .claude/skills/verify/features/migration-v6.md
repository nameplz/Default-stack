# Upgrade v4 and v5 databases to v6

The coordinator runs `init` on an existing DB to keep Run history and use schema v6.

## Sub-features

- See an upgrade instruction when opening v4 or v5 data with the current CLI.
- Upgrade in place and repeat `init` safely.
- Resume a preserved Dispatch with Run notes and create a Cursor Task.

## How to get to it (user POV)

Reopen a repository with an existing v4 or v5 State DB after upgrading the plugin. Initialize the same DB path and continue a waiting Dispatch.

## Driving it with sandbox.py

Run `"$helper" drive "$sandbox" migration-v6` after launch and doctor.

1. Use the historical v4 and v5 CLIs to create separate DBs. Give each a Run, Task, and waiting Dispatch with a saved session and question. Add a Run note to the v5 DB.
2. Run current `status` against each DB and require the upgrade instruction. Run current `init` on each path. Compare preserved records and check that each Run has two Claude slots.
3. Add a Run note, answer the preserved question, and resume the same Dispatch in turn 2. Check repeat `init` and database integrity. Create a Cursor Task. Inspect `migration-v4.json` and `migration-v5.json`.

## Gotchas

- The fixture CLIs come from `c94b299` and `a0c2f88`. The launch DB remains available for doctor.
- See [version checks and migration](../../../../plugin/skills/team-up/scripts/team_up_db.py) and [the coordinator guide](../../../../plugin/references/team-up.md#L17).
