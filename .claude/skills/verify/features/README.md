# Team-up verification map

Use one entry per user-facing journey. Run `scripts/verify` as described in [verify](../SKILL.md) to execute all 19 journeys.

## Features

| Journey | Recipe | Drive argument |
| --- | --- | --- |
| 1 | [Single Dispatch lifecycle](lifecycle.md) | `lifecycle` |
| 2 | [Ask, answer, and resume](questions.md) | `questions` |
| 3 | [Decision gate and merge dependency](gate.md) | `gate` |
| 4 | [Coordinator instructions and follow-up](instructions.md) | `instructions` |
| 5 | [Review changes in the main checkout](review-main.md) | `review-main` |
| 6 | [Run board and fix-turn occupancy](board.md) | `board` |
| 7 | [Run notes](run-notes.md) | `run-notes` |
| 8 | [Worker progress and stalled status](progress.md) | `progress` |
| 9 | [HTML board and watch](board-html.md) | `board-html` |
| 10 | [Pull request follow-up](pr-follow-up.md) | `pr-follow-up` |
| 11 | [v4·v5 DB에서의 이관 호환성](migration-v6.md) | `migration-v6` |
| 12 | [Run a Cursor Task when Claude slots are full](cursor-claude-cap.md) | `cursor-claude-cap` |
| 13 | [v6 DB를 현재 스키마로 이관](migration-v7.md) | `migration-v7` |
| 14 | [Codex 동일 세션 수동 재개](resume-same.md) | `resume-same` |
| 15 | [Run 동의에 따른 자동 재개](auto-continue.md) | `auto-continue` |
| 16 | [확인된 워커 사용 한도](usage-limits.md) | `usage-limits` |
| 17 | [v7 DB를 현재 스키마로 이관](migration-v8.md) | `migration-v8` |
| 18 | [Grok Build worker fixture](grok-live.md) | `grok-live` |
| 19 | [v8 DB를 v9로 이관](migration-v9.md) | `migration-v9` |

## Driving conventions

- Use a new sandbox and evidence directory for every drive. The helper takes IDs and turn numbers from CLI responses.
- Run the worker commands from the assigned checkout using the same explicit DB. Worker-role commands exercise the SQLite CLI interface. Host execution and live model behavior require a separate run.
- Check the action, exit code, status, and Git or DB effect. `reserve` can return JSON `null` with exit 0. A successful exit alone does not prove a Dispatch was allocated.
- Record unreachable end states as FAILING. Keep the command and error or state that demonstrates the failure. Clean up and verify that the evidence still exists.
