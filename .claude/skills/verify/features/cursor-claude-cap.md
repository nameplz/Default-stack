# Run a Cursor Task when Claude slots are full

The coordinator has four total slots. Two open Claude Dispatches fill the default Claude cap.

## Driving it with sandbox.py

Run `"$helper" drive "$sandbox" cursor-claude-cap` after launch and doctor.

1. Create three Claude Tasks and a Cursor Task.
2. Reserve the first two Claude Tasks. Require `reserve --task` on the third Claude Task to return JSON `null`.
3. Reserve without `--task`. Require the next Dispatch to belong to the Cursor Task. Check that another reservation returns `null` with a total slot still free.
4. Call `begin` and `started` for Cursor. Check that the JSON board lists the running Cursor Task and reports two Claude slots.
5. Call `done`, acknowledge the event, and record the worker exit. Require the Cursor Dispatch to close successfully. Inspect `cursor-board.json` and `status.json`.
