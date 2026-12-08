# apply-stack

Block recurring mistakes with checks and structure. Run the app and keep evidence. Gate auto-merge on passing checks. Prove each criterion with a real run.

## 1. Survey the repository

- Confirm Git and report uncommitted changes. Preserve user changes.
- Identify the language, package manager, task runner (`package.json` scripts, `Makefile`, `justfile`, `pyproject.toml`), lint, type checks, tests, CI, and app entry points.
- Check the remote and default branch (`gh repo view --json nameWithOwner,defaultBranchRef,visibility`).
- If there is no runnable UI, CLI, TUI, or API, report that and skip step 3.
- Summarize in a short table before proceeding.

## 2. One verify command and CI

- Run existing checks through one `verify` command in the repo's task runner. Reuse an equivalent command. Keep short wrappers in the existing toolchain.
- Exit nonzero on violations. Promote blocking warnings to errors.
- Run fast runtime checks in `verify`. Document when to run slow checks separately, such as `verify:ui`.
- CI runs only `verify`, only on PRs. On GitHub, use job `verify` in `.github/workflows/verify.yml`. Branch protection requires up-to-date branches, so post-merge checks would repeat the run. Match local runtime pins.

## 3. Verification skill and feature map

- Use pstack `create-verification-skill` at `.claude/skills/verify/`. For an existing skill, use pstack `maintain-verification-skill`.
- Map 3-5 real user features. Run one end to end and verify evidence survives cleanup. Keep evidence outside the repo or in an ignored path.
- Get approval before sending input to a paid model or external service. Tell the user if verification tests only committed HEAD.
- Claude Code and Cursor read `.claude/skills`. Link it for Codex with `mkdir -p .agents/skills && ln -sfn ../../.claude/skills/verify .agents/skills/verify`.

## 4. Recurring mistakes as checks

- Use pstack `correct`. Pick one or two mistakes seen at least twice in Git history, reverts, or reviews. If none qualify, report "no evidence".
- Try structure, then types, then lint or CI, then a behavior test. Use the first that works.
- Recreate each past mistake in a temporary checkout or fixture. Show the check fails there and passes on current code.

Add any missing checks below to `verify`. Name the fix in each error.

| Check | How |
|---|---|
| Architecture boundaries | Use packages, `internal/`, or visibility first. Otherwise use dependency-cruiser or `no-restricted-imports` (JS/TS), import-linter (Python), or depguard (Go). Check boundaries already kept or previously crossed |
| No comments | Fail on source comments. Exempt tool directives (lint, type, coverage), license headers, shebangs, and generated files. Tell authors to move the reason into a name, type, test, or commit message. For many existing comments, enforce on lines changed since the merge base and report that scope. Review old comments with pstack `no-comments` |

## 5. Auto-merge on the required check

Require PRs for the default branch and gate auto-merge on `verify`.

Show the GitHub settings commands and get user approval before running them. Set the required check before opening the CI PR. That PR's `verify` run proves the gate works.

Read and preserve existing default-branch protection. Include `gh pr list --state open` in the approval review. Open PRs without the workflow must update from the default branch before merging.

```sh
gh api repos/<owner>/<repo>/branches/<default>/protection   # classic protection, 404 if none
gh api repos/<owner>/<repo>/rules/branches/<default>        # rulesets that apply to the branch
```

Choose one change based on the current protection.

| Current state | Change |
|---|---|
| Ruleset | Add `verify` to `required_status_checks`, creating the rule if needed. Preserve classic protection |
| Classic protection with required status checks | `gh api -X POST repos/<owner>/<repo>/branches/<default>/protection/required_status_checks/contexts -f 'contexts[]=verify'` |
| Classic protection without status checks | `PUT .../protection` with existing settings plus `required_status_checks: {"strict": true, "contexts": ["verify"]}`. Show before and after JSON |
| No protection | `PUT .../protection` with `{"required_status_checks":{"strict":true,"contexts":["verify"]},"enforce_admins":false,"required_pull_request_reviews":null,"restrictions":null}` |

Then `gh repo edit --enable-auto-merge --delete-branch-on-merge`.

- Match the job name in `.github/workflows/verify.yml` exactly. PRs wait indefinitely for a context CI never reports.
- Confirm `verify` is required and prior protection remains.
- If branch protection is unavailable (for example, a private repo on a free plan), stop and tell the user that auto-merge would merge immediately.

## 6. Agent rules

Keep `AGENTS.md` as the source of truth, with:

- Require `<verify command>` before completion and state that CI runs it too.
- Deliver through `ship-it` pull requests. Never push to the default branch.
- Where the verification skill lives (`.claude/skills/verify/`, linked from `.agents/skills/verify`).
- Check saved feedback on correction. Use Claude Code memory, `~/.codex/corrections.md`, `~/.cursor/corrections.md`, or `~/.gemini/corrections.md` (agy). Append `date | repo | correction` for new entries. Flag repeats and suggest pstack `correct`. Run it only with user approval.
- The table `| Rule | Enforced by | Past mistake it catches |`, with commit hashes where any.

Add `@AGENTS.md` to `CLAUDE.md` and preserve its content. Don't copy the same text into both files.

## 7. Finish

- Rerun `verify` from scratch.
- Report these criteria in a table with command output or file paths.
  1. verify command
  2. CI running the same command
  3. verification skill and feature map, with run evidence
  4. at least one recurring mistake blocked by a check, plus boundary and comment checks
  5. auto-merge gated on the required `verify` check
  6. rule-to-enforcement table
- Leave changes uncommitted. Show the files and suggest `ship-it`. Confirm the delivery PR passes `verify` under the required check.

## Don't

- Run `formal` or `explore` here. Those skills build on this setup.
- Weaken tests or journeys to pass. Report failures.
- Put automatable rules in `AGENTS.md` without checks.
