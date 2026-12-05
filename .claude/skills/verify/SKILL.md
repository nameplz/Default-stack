---
name: verify
description: Verify the team-up coordinator and worker CLI in a disposable Git repository. Use for team-up behavior changes, lifecycle regressions, or reports about dispatch, gates, resume, delivery, and cleanup.
---

# Verify team-up

Use the real [team-up CLI](../../../plugin/skills/team-up/scripts/team_up.py) and follow the [coordinator guide](../../../plugin/references/team-up.md). Read the [feature map](features/README.md) to select a journey.

## Launch

Run from the repository root in a POSIX shell. The helper uses Git and Python 3. The default verification interpreter is `/usr/bin/python3`. If it is unavailable or the CLI warns about SQLite, set `VERIFY_TEAM_UP_PYTHON` to an absolute path to a Python with the SQLite fix required by the guide.

```sh
helper=.claude/skills/verify/scripts/sandbox.py
evidence=$(mktemp -d /tmp/verify-team-up-evidence.XXXXXX)
sandbox=$("$helper" launch "$evidence")
```

Launch creates a new Git repository at the current revision's first parent and adds a linked worktree on branch `worker`. The current revision is available as `FETCH_HEAD` for the merge journey. The first parent must contain `README.md`. Launch calls `init` with an absolute `--db` inside the sandbox. The printed path identifies the sandbox. Run doctor before driving it.

## Doctor

```sh
"$helper" doctor "$sandbox"
```

Require exit 0 and `"ready": true`. Doctor checks the CLI source hash, Python and SQLite version, Git common directory, linked worktree, database identity, schema version, and integrity. It reads an idle DB and logs diagnostics in the evidence directory.

## Drive

Read the chosen [feature recipe](features/README.md). Start a fresh sandbox and evidence directory for each journey.

```sh
"$helper" drive "$sandbox" lifecycle
```

Use the drive argument from the [feature map](features/README.md). Exit 0 means PASS, exit 1 means a user-facing check is FAILING, and exit 2 means the helper could not finish. Rerun doctor after a failed drive and inspect the transcript before classifying it. Clean up after each attempt.

The helper runs the coordinator commands as CLI subprocesses in the disposable repository. It runs worker commands as separate CLI subprocesses in the assigned checkout. Runtime handles and session IDs identify shell-role turns. Live host verification covers launch, permissions, notifications or shell-handle polling, and real session resume. The agy worker fixture checks argv, including `--disable-slash-commands`, stream parsing, an answered-question follow-up, one automatic resume after a normal incomplete turn, conversation-file and context-hash refusals, a recovered `TOOL_ERROR`, and failure reconciliation through `worker-turn` and `worker-reconcile`. For a live agy check, use a disposable linked worktree and an absolute DB path in an approved host shell. Record a question in the first turn and verify that the resumed conversation can use `done` after the coordinator answers. Confirm one automatic resume of a normal incomplete turn.

The board and PR follow-up journeys use a local fake `gh` on the sandbox's PATH. The [migration journey](features/migration-v6.md) creates separate v4 and v5 DBs with historical CLIs from the fetched Git history.

[v6 이관 여정](features/migration-v7.md)은 v6 CLI와 일회용 백업·손상 DB를 사용한다. [v7 이관 여정](features/migration-v8.md)과 [v8 이관 여정](features/migration-v9.md)은 이관 뒤 기존 Task(`model: null`, `effort: null`)와 자동 재개 예약이 그대로 조회되는지 확인한다. [수동 재개 여정](features/resume-same.md)은 가짜 Codex의 호출 횟수, PID, brief 일치 여부를 DB와 대조한다. [자동 재개 여정](features/auto-continue.md)은 Claude CLI, Codex exec, Grok Build stream-json, agy print의 양쪽 스트림과 실제 종료, 픽업, 슬롯 대기를 재생한다. [사용 한도 여정](features/usage-limits.md)은 마스킹한 출력과 가짜 시계·워커를 사용한다. 실호스트 검증은 승인된 셸에서 일회용 저장소와 절대 DB 경로로 따로 실행한다.

For the real Grok Build worker, follow the [Grok Build live journey](features/grok-live.md). Use `launch --live-grok` to place the disposable worktree and DB under the team-up Grok journey directory.

## Evidence

Keep the directory printed by `mktemp`. Record its path and the journey name in the result.

- `commands.jsonl` records each command, working directory, stdout, stderr, and exit code.
- `status.json`, `events.json`, and `messages.json` show the CLI's final view and stored effects. The SQLite dump is read-only.
- `git-state.json` records worktree placement, branch refs, and file status. Review and delivery journeys also save the Git patches.
- `verdict.json` shows the checks that determined the outcome. See each recipe for its extra JSON, text, and HTML artifacts.

Use the CLI responses and observed Git effects as the proof. Use the DB event dump to explain what was recorded. Correlate the IDs across actions, events, and final state. Record a failed expected outcome in the feature's Gotchas with the command and observed result.

## Cleanup

```sh
"$helper" cleanup "$sandbox"
test ! -e "$sandbox"
test -s "$evidence/commands.jsonl"
test -s "$evidence/cleanup.json"
```

The helper deletes its disposable repository, linked worktree, and DB. Keep the separate evidence directory and check that the transcript, verdict, and every journey-specific artifact survived. The app's `cleanup <run>` command lists delivery candidates. The lifecycle journey checks that list and exercises ordinary Git worktree removal before sandbox teardown.

## Helpers

[Executable sandbox.py](scripts/sandbox.py) owns the `launch`, `doctor`, `drive`, and `cleanup` invocations above. Use `commands.jsonl` to replay individual commands while the sandbox exists.
