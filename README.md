# Default-stack

Skills for Claude Code, Codex, Grok Build, Cursor, and Antigravity (agy). Shape a vague idea in casual chat, then set up repositories where checks enforce the rules instead of instructions, and changes merge themselves once `verify` passes.

```
coffee-chat
apply-stack → ship-it ← team-up, formal, explore
```

| Skill | Does |
|---|---|
| `coffee-chat` | Casual chat that shapes the idea, written up as docs at the end |
| `apply-stack` | One-time repo setup: a single verify command, CI, a verification skill, checks that block recurring mistakes, and auto-merge gated on `verify`. With your approval, it sets branch protection before the pull request that adds CI |
| `ship-it` | Deliver a change as a pull request that merges itself once `verify` passes |
| `formal` | Formally verify the riskiest property and keep the proof in line with the code. A proof that runs in about two minutes gates merges; a slower one runs on a schedule |
| `explore` | Drive a release through the feature map and ship a fix PR for each bug reproduced twice, at most 5 per run |
| `team-up` | Coordinate Claude, Codex, Grok Build, and agy workers in separate Git worktrees, or assign read-only reviews of the main checkout, from Claude Code, Codex CLI, Grok Build, Cursor, or interactive agy, with Run state in SQLite |

Every skill runs only when you invoke it. Docs go to existing project docs when they fit, otherwise to `docs/default-stack/`.

## Install

`apply-stack`, `ship-it`, `formal`, and `explore` read skills from pstack, so install it first. Claude Code installs it from [cursor/plugins](https://github.com/cursor/plugins/tree/main/pstack) (`/plugin marketplace add cursor/plugins`, then `/plugin install pstack@cursor-plugins`). Codex and agy install the port [michael-denyer/pstack-claude](https://github.com/michael-denyer/pstack-claude). Cursor installs pstack and `cursor-team-kit` from the Cursor Marketplace, with no link step.

Optional: pstack is a Cursor plugin, and some skills its workflows use come from Cursor's `cursor-team-kit` plugin, which other harnesses don't bundle. Everything works without them. To add them, link them from [cursor/plugins](https://github.com/cursor/plugins). Claude Code uses `deslop`, `control-ui`, and `control-cli`. Codex and agy use `control-ui` and `control-cli`. The commands below link the Claude Code marketplace copy if it exists, otherwise a clone at `~/.cursor-plugins`. Run them once. `claude plugin marketplace update` updates the Claude Code copy, and `git -C ~/.cursor-plugins pull` updates the clone.

macOS and Linux:

```sh
root=~/.claude/plugins/marketplaces/cursor-plugins
[ -d "$root" ] || { root=~/.cursor-plugins; [ -d "$root" ] || git clone https://github.com/cursor/plugins "$root"; }
src=$root/cursor-team-kit/skills
mkdir -p ~/.claude/skills ~/.agents/skills
for s in deslop control-ui control-cli; do ln -sfn "$src/$s" ~/.claude/skills/$s; done
for s in control-ui control-cli; do ln -sfn "$src/$s" ~/.agents/skills/$s; done
```

Windows (PowerShell; directory junctions need no administrator rights):

```powershell
$root = "$HOME\.claude\plugins\marketplaces\cursor-plugins"
if (-not (Test-Path $root)) { $root = "$HOME\.cursor-plugins"; if (-not (Test-Path $root)) { git clone https://github.com/cursor/plugins $root } }
$src = "$root\cursor-team-kit\skills"
New-Item -ItemType Directory -Force "$HOME\.claude\skills", "$HOME\.agents\skills" | Out-Null
foreach ($s in 'deslop', 'control-ui', 'control-cli') { New-Item -ItemType Junction -Force -Path "$HOME\.claude\skills\$s" -Target "$src\$s" | Out-Null }
foreach ($s in 'control-ui', 'control-cli') { New-Item -ItemType Junction -Force -Path "$HOME\.agents\skills\$s" -Target "$src\$s" | Out-Null }
```

Claude Code:

```
/plugin marketplace add nameplz/Default-stack
/plugin install default-stack@default-stack
```

Invoke with `/default-stack:coffee-chat`.

Codex:

```
codex plugin marketplace add nameplz/Default-stack
codex plugin add default-stack@default-stack
```

Invoke by mentioning the skill with `$` (registered as `default-stack:coffee-chat`; list with `/skills`).

Cursor on a Teams or Enterprise plan: an admin adds `https://github.com/nameplz/Default-stack` under **Dashboard > Plugins & MCPs > Team Marketplaces > Add Marketplace > Import from Repo**, then members install `default-stack` from **Customize**.

Cursor, as a local plugin from a checkout of this repository (copy it; a symlink does not load), then run **Developer: Reload Window**:

```sh
mkdir -p ~/.cursor/plugins/local
cp -R plugin ~/.cursor/plugins/local/default-stack
```

Grok Build CLI, from a checkout of this repository:

```
grok --plugin-dir ./plugin
```

Invoke with `/coffee-chat`.

Antigravity (agy), from a checkout of this repository:

```
agy plugin install ./plugin
```

Invoke with `/default-stack:coffee-chat`.

## Update

Claude Code, in your shell (then restart Claude Code):

```
claude plugin marketplace update default-stack
claude plugin update default-stack@default-stack
```

Codex:

```
codex plugin marketplace upgrade default-stack
codex plugin add default-stack@default-stack
```

Cursor local plugin: pull this repository, replace the copy, then run **Developer: Reload Window**:

```sh
rm -rf ~/.cursor/plugins/local/default-stack
cp -R plugin ~/.cursor/plugins/local/default-stack
```

Grok Build CLI: pull this repository and restart Grok Build with the plugin directory.

agy: pull this repository, then rerun `agy plugin install ./plugin`.

## Team-up

Run `/default-stack:team-up` in the Claude desktop app's Code tab, the Claude Code CLI, an interactive agy session you start directly, the Cursor editor Agent chat, or an interactive Grok Build session, or invoke `$default-stack:team-up` in an interactive Codex CLI session. Install Python 3 with SQLite's WAL-reset fix (SQLite 3.51.3+, or the 3.44.6+/3.50.7+ backports; `init` and `status` warn otherwise) and the CLI for each external worker type you use (Claude, Codex, Grok Build, or agy). See the [coordinator guide](plugin/references/team-up.md).

Create a Task with `--worker cursor` to run Grok Build using its own login. Existing `cursor` Tasks keep that worker type. See the [Grok Build worker procedure](plugin/references/team-up/cursor.md#cursor-worker).

Create a Task with `--worker agy` to run Antigravity in a linked worktree. Use the saved conversation ID for question and instruction follow-ups. See the [agy worker procedure](plugin/references/team-up/agy.md#agy-worker).

Pass `--model <model>` and `--effort <level>` to `task-create` to set a per-Task model or reasoning effort. Omit either flag to keep the worker CLI's default. The launcher passes `--model` to all four workers, `--effort` to Claude and agy, `-c model_reasoning_effort=<quoted>` to Codex, and `--reasoning-effort` to Grok Build. Both values are part of the resume context hash and appear next to the worker name on the board.

Terms basis:

- [Anthropic legal and compliance](https://code.claude.com/docs/en/legal-and-compliance) says OAuth authentication is intended exclusively for purchasers of Claude Free, Pro, Max, Ultra, Team, and Enterprise subscription plans and is designed to support ordinary use of Claude Code and other native Anthropic applications. It says Anthropic does not permit third-party developers to offer Claude.ai login into their own applications, or to route requests through Free, Pro, Max, or Ultra plan credentials on behalf of their users. It says advertised usage limits for Pro, Max, and Ultra plans assume ordinary, individual usage of Claude Code and the Agent SDK.
- [Use the Claude Agent SDK with your Claude plan](https://support.claude.com/en/articles/15036540) says that, signed in with a Claude plan, the Claude Agent SDK and `claude -p` still draw from your subscription limits.
- [Codex non-interactive mode](https://developers.openai.com/codex/noninteractive) says `codex exec` runs Codex non-interactively in scripts and CI. It says `codex exec` reuses saved CLI authentication by default and that CI commonly supplies credentials explicitly.
- [Grok Build headless mode](https://github.com/xai-org/grok-build/blob/main/crates/codegen/xai-grok-pager/docs/user-guide/14-headless-mode.md) documents `grok -p` for scripting and automation.
- [Antigravity terms §6](https://antigravity.google/terms), as changed on 2026-12-01, permits the use of the unmodified CLI in headless mode and its invocation as a subagent through supported interfaces.

What you see and control:

| Command | Does |
|---|---|
| `board <run>` | Tasks grouped as 내 차례, 진행 중, 검토 대기, 머지 중, 막힘, 완료, with worker progress, worktree diff stats, and stalls after 30 minutes. `--json` and `--html` use the same groups |
| `board <run> --html [PATH] [--watch N]` | A self-contained HTML board that refreshes itself. With `--watch`, it rewrites the page every N seconds without the coordinator and leaves a final page when the Run finishes |
| `progress <dispatch> --turn N [--step k/n] <text>` | A worker reports its plan step. The board updates; the coordinator is not woken |
| Run notes | Shared notes scoped to one Run, passed to each worker's next turn |
| `pr-open`, `pr-policy`, `pr-arm`, `pr-sync`, `wait --sync-prs` | Follow up on pull requests after delivery. Policy is `hold` by default; `auto` needs its own approved gate |

An unanswered question stays in 내 차례. After the answer is saved, and before the next `begin`, that waiting Dispatch stays in 진행 중. After `stop` on that unanswered question, the Task stays in 내 차례 with fact `중단 요청됨, 종료 확인 필요` and keeps its slot. Confirm the worker is gone, then run `exited <dispatch> --turn <turn> --code <code> --stopped` to close it.

Fix turns occupy a worker slot, like first turns.

Same-session resume stays manual until you opt in. To opt in, create the Run with `run-create --auto-continue` on an active Codex CLI coordinator. The flag is off by default. It resumes one normal incomplete turn, and the next one waits for you. Supported workers are Codex `exec`, Claude CLI `stream-json`, Grok Build `stream-json`, and agy print. Claude, Grok Build, and agy automatic resume use a linked worktree. Question answers and completion follow-ups still open with `begin`. Claude Desktop, agy, Grok Build, and Cursor editor coordinators keep their existing follow-up steps. When you ask, the active Codex CLI coordinator resumes the Codex session with `resume-same`. The steps are in [manual resume](plugin/references/team-up/resume.md#codex-워커의-수동-재개) and [automatic resume](plugin/references/team-up/resume.md#정상-미완료-턴-자동-재개).

Usage-limit resume reserves a worker only for a confirmed limit, and only on a Run created with `--auto-continue`. No worker has that automatic reservation enabled. The limits are in [worker usage limits](plugin/references/team-up/usage-limits.md#워커-사용-한도).

On an `--auto-continue` Run, a successful incomplete turn can be reserved even with ordinary stderr warnings. `wait` returns when another Dispatch ends and frees a Run slot. A Codex turn whose reservation expired or failed before start approval can be reserved again with `resume-same`. If the host wrapper disconnected, confirm the recorded process is gone, then close the turn with `exited --stopped`. The steps are in [resume and exit recovery](plugin/references/team-up/resume.md#codex-워커의-수동-재개).

Run state uses schema v9. Run `init` once on the existing absolute path to migrate a v3, v4, v5, v6, v7, or v8 DB. Pass the same `--db` if you use a custom path. Other commands on one of those DBs stop and print ``v3~v8 DB는 기존 절대 경로에 `init`을 한 번 실행해 v9로 이관한다.`` Before the switch, confirm a running v6 worker has exited with the previous CLI and reconcile its state. Back up the SQLite files, then switch the coordinator and worker CLIs together. To go back, use that backup with the previous CLI. For a v2 or older DB, keep it for Run history and run `init` on a new absolute path.

## Development

Before you call a change done, run the same checks CI runs:

```sh
scripts/verify
```

It runs the unit tests and blocks `plugin/` changes without a version bump, links from `plugin/` to files outside it, and new comments. Pull requests to `main` merge only after `verify` passes. The verification skill that drives team-up end to end is in [`.claude/skills/verify/`](.claude/skills/verify/SKILL.md). Agent rules are in [AGENTS.md](AGENTS.md).

## License

MIT
