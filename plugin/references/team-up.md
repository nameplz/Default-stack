# Coordinate a run with team-up

Use one coordinator for one active Run in one local Git repository. Start only workers owned by the Run. Keep their execution handles and SQLite records so you can recover after a coordinator restart.

Use `claude`, `codex`, `cursor`, or `agy` for Tasks. `cursor` runs Grok Build.

## Identify the host and open the Run

1. In the Claude desktop app's Code tab, use the host's side-session tools when they are available. Note whether the current turn came from the user or a background notification. In the Claude Code CLI, use shell jobs for external workers. In an interactive Codex CLI session, follow the [Codex coordinator procedure](#codex-coordinator). In an interactive agy session, follow the [agy coordinator procedure](#agy-coordinator). In the Cursor editor Agent chat or an interactive Grok Build session, follow the [Cursor coordinator procedure](#cursor-coordinator).
2. Use Python 3 with the SQLite WAL-reset fix for the coordinator and worker commands. For Claude workers, use the same executable in the Bash allow rule. `init` and `status` warn if the current Python uses an affected version. The fix is in SQLite 3.51.3 and later, with backports starting at 3.44.6 and 3.50.7 on their respective branches. [SQLite's WAL-reset notes](https://www.sqlite.org/wal.html#the_wal_reset_bug)
3. Resolve `scripts/team_up.py` relative to the installed `SKILL.md`. Set `script` to its absolute path and `python` to the selected Python executable. Run `init` from the target repository before any worker connects. Keep the absolute DB path returned by `init`. Set `db` to that path and `state_dir` to its parent. Give each worker the same DB path. Worktree and merge checks use the Git common directory saved at `init`, so with an absolute `--db` path they work from any directory.
4. On pickup, reuse the saved DB path and open the existing Run with `status <run-id>`. Reconcile its worker handles, worktrees, unprocessed events, and pending questions before reserving anything. The DB path defaults to `~/.local/state/default-stack/team-up/<repo-id>.db`. The ID is the first 16 hex digits of the SHA-256 of the real path returned by `git rev-parse --path-format=absolute --git-common-dir`.
5. For a new Run, use `run-create --goal <goal> --slots <count>`. Set `--claude-slots <count>` to cap concurrent Claude workers. The default is 2 and the maximum is 3. Keep the Run ID for pickup. Set `--base <ref>` when a dependency requires a merge into a designated branch. Use `task-create` to record each Task's worker type, goal, editable paths, and required completion evidence. Add optional `--model <model>` and `--effort <level>` to override a Task's model or reasoning effort; omit them to keep the worker CLI's default. Create prerequisites first. Use `--after` for a completion dependency and `--after-merge` for a merge dependency. Add any user decision gate with `--gate <name>`. Record the user's decision with `gate` before dispatching dependent work.

Use the local script's `--help` for command arguments. The examples put `--db` before the subcommand. Replace the shell variables and example values with the actual Run values. Replace the example `python3` with the selected executable if you use a different one.

v3~v8 DB는 기존 절대 경로에 `init`을 한 번 실행해 v9로 이관한다. 실행 중인 v6 워커는 이전 CLI로 종료를 확인하고 상태를 조정한다. SQLite 백업을 남기고 코디네이터와 워커 CLI를 함께 교체한다. 이전 버전으로 돌아갈 때는 백업과 이전 CLI를 함께 사용한다. v2 이하 DB는 이력을 위해 보존하고 새 절대 경로에 `init`을 실행한다.

Saved agy Tasks and Dispatches use the same lifecycle as new agy work. Check existing runtime handles and reconcile confirmed exits before resuming or retrying.

### Codex coordinator

Start an interactive Codex CLI session in the target repository. Use the absolute directory that will hold the Run DB as `state_dir`.

```sh
codex -C "$repo" -s workspace-write --add-dir "$state_dir" -a on-request
```

Use the same DB commands as the Claude hosts. Open the Run with `init`, `run-create`, and `task-create`. Dispatch workers with `reserve`, `begin`, and `started`. Track work with `wait`, `ack`, `status`, `turn-ended`, and `exited`. Finish with `delivered` and `cleanup`.

The coordinator's `workspace-write` sandbox protects the Git directory and blocks network access. Use the `on-request` approval prompt to run Git metadata writes outside the sandbox, including `git worktree add`, `git worktree remove`, staging, and commits. Request the same escalation for `codex exec` and `claude -p` launches and resumes. A worker launched inside the coordinator's sandbox inherits its restrictions and can fail on authentication, network access, or session writes.

Use the [Codex worker commands](#codex-worker) with `-s workspace-write --add-dir "$state_dir"`. For Claude workers, use the [Claude CLI commands](#claude-worker) with `--output-format json` and the Task's `--allowedTools` rules. Resume Claude with its saved session ID and check `permission_denials` after each turn. Side sessions and `Agent` with `isolation: worktree` are available only in the Claude desktop app's Code tab.

Start each worker with a short yield in the unified shell tool `exec_command` and save its session handle. Save the worker PID and its process start identity, plus the paths to its output and exit-status files. Poll each handle with an empty `write_stdin` call. Alternate polling with `wait <run-id> --timeout 30` during the active turn. After each return, reconcile questions, `done` reports, and exits, then pass the returned cursor to `ack`. While you have the handle, record `exited` only after it reports the actual exit code. Worker completion does not start a new Codex coordinator turn.

Keep the coordinator turn active until running workers exit when possible. If you must end the turn, save the coordinator's thread ID. Resume that exact thread with the same repository, sandbox, state directory, and approval flags.

```sh
codex resume -C "$repo" -s workspace-write --add-dir "$state_dir" -a on-request \
  "$coordinator_thread_id" "Pick up Run $run_id using DB $db"
```

Pass the absolute DB path in the prompt. Use the saved thread ID every time and avoid `--last`. Treat shell-session handles as unavailable after a coordinator restart. Check `status` and verify each worker using its saved PID and process start identity. Read its saved output and exit-status files to reconcile reports and confirmed exits. Keep the slot reserved while liveness is unknown.

#### Codex 워커의 수동 재개

활성 Codex CLI 코디네이터가 사용자의 지시를 받은 경우에 사용한다. 같은 Codex 자격 증명 환경과 세션, worktree, 브랜치가 필요하다. 질문 답변과 완료된 PR의 후속 작업에는 기존 `begin` 절차를 사용한다. Claude CLI·Desktop, Cursor 편집기, Grok Build, agy 코디네이터는 각 호스트의 기존 절차를 따른다.

1. `begin`으로 첫 턴을 연다. 기존 brief를 접근이 제한된 파일에 저장하고, 워커가 실행할 검사 명령마다 `--verify-command`를 준다. 편집 Task의 경로가 제한된 Git 검사 명령도 여기에 포함한다. 다음 명령을 호스트에서 승인된 셸 작업으로 실행하고 셸 핸들을 저장한다.

   ```sh
   "$python" "$script" --db "$db" codex-turn "$dispatch" --turn 1 --host-approved \
     --brief-file "$brief_file" --verify-command "$approved_check"
   ```

2. `codex-reconcile "$dispatch" --turn 1`로 기동과 종료를 조정한다. 호스트 래퍼가 프로세스 종료와 두 출력 스트림의 EOF를 확인한다. `status`의 `codex_exits`에 현재 세션, 종료 코드, 판독 결과, 증거 경로가 남는다. exit 0과 현재 턴의 `turn.completed`, 저장 세션이 일치하는 미완료 턴만 예약한다. 질문이나 이미 도착한 답변이 남으면 먼저 질문 경로를 사용한다.
3. 직전 런타임의 커밋·PR·게시 등 외부 효과를 점검한다. 증거가 불충분하거나 작업이 중복될 가능성이 있으면 사용자에게 확인한다. 점검한 worktree의 현재 HEAD로 예약한다. 예약은 Task와 worktree를 보유하며 실행 슬롯을 반환한다.

   ```sh
   "$python" "$script" --db "$db" resume-same "$dispatch" --turn "$from_turn" \
     --confirmed-head "$checked_head" --side-effects-checked
   ```

4. 기존 Codex 호스트 실행 승인이 있는 경우에만 예약을 취득한다. `--host-approved`는 코디네이터의 확인 기록이다. 호스트 실행 권한은 실제 승인된 셸 작업에서 부여된다. 아래 첫 명령이 반환한 토큰은 비공개 상태 경로에 저장하고, 둘째 명령은 같은 승인 절차를 거쳐 호스트에서 실행한다.

   ```sh
   "$python" "$script" --db "$db" resume-same "$dispatch" --turn "$from_turn" \
     --claim "$coordinator_instance" --host-approved
   "$python" "$script" --db "$db" codex-turn "$dispatch" --turn "$next_turn" \
     --token "$claim_token" --host-approved
   ```

   래퍼는 취소와 토큰을 다시 대조한 뒤 새 턴과 시작 허가를 한 번 커밋한다. 그 트랜잭션의 brief로 최신 Run notes, 지시, 이전 답변, 승인된 검사 명령을 구성한다. 재개 직후 메시지는 미소비 상태로 남는다. 메인 체크아웃 리뷰는 전용 상태 디렉터리와 읽기 전용 Codex 권한 프로필을 사용한다.
5. `codex-reconcile "$dispatch" --turn "$next_turn"`를 실행해 저장된 PID와 시작 식별자를 등록하고 확인된 종료를 반영한다. 직접 보고할 때는 재개 턴의 `started`와 `exited --host-evidence`에 같은 `--token`을 제공한다. 실제 종료와 EOF를 확인하기 전에는 일반 `exited`를 사용하지 않는다. 동일 종료 보고를 다시 실행해도 상태가 유지된다.

픽업할 때 `status`에서 예약의 소유자와 상태를 확인한다. 호스트 셸 승인을 받지 못했다면 시작 허가 전에 `resume-same --release-token <토큰>`으로 취득을 반환한다. 예약은 호스트 승인 대기로 돌아가며 기존 토큰은 무효화된다. 허가 전에 코디네이터가 종료됐다면 새 소유자가 `--replace-owner <이전 소유자>` 또는 `--replace-token <이전 토큰>`으로 취득한다. 시작 허가 전에 만료되거나 실패한 예약은 같은 턴에서 3단계부터 다시 진행할 수 있다. 허가 뒤에는 `codex-reconcile`로 조정한다. 미생성이 확인되면 인계 실패로 닫는다. 실행 여부가 불명확하면 슬롯과 worktree를 계속 보유하며 보드에 확인 필요 상태를 표시한다.

`stop`, `abandon`, `takeover`가 시작 허가보다 먼저 기록되면 워커 호출은 취소된다. 허가 뒤에는 래퍼가 해당 워커를 중지하고 종료를 확인할 때까지 인수를 보류한다. 턴별 brief, 출력을 수집한 파일, 종료 기록은 DB 옆의 접근 제한 디렉터리에 있다. 공유할 증거에는 프롬프트, 원문 출력과 비밀 값을 가린다.

`codex-turn`이나 `worker-turn`이 `runtime.json`을 쓴 뒤 종료 보고 없이 끊겼다면 `worker-reconcile`에서 첫 턴도 `action_reason: runtime-unconfirmed`로 확인할 수 있다. 사용자가 호스트에서 기록된 PID와 프로세스 그룹이 사라졌음을 확인하면 `stop`을 기록한 뒤 `exited <Dispatch> --turn <턴> --code <종료 코드> --stopped`로 턴을 닫고 슬롯을 반환한다. 종료 코드를 확인할 수 없으면 1을 기록한다. 재개 턴에는 시작할 때 받은 `--token`을 함께 전달한다. 래퍼가 실행 중이거나 PID 또는 프로세스 그룹이 남아 있으면 슬롯을 계속 보유한다.

첫 턴에서 `stop` 또는 `abandon --reason`을 기록했다면 `codex-reconcile`로 자식 미생성을 확인하고 각각 `stopped` 또는 `abandoned`로 닫을 수 있다. 호스트 잠금 아래 `exit.json`이 `created: false`이고 런타임 기록이 없을 때 슬롯을 반환한다.

#### 정상 미완료 턴 자동 재개

활성 Codex CLI 코디네이터에서 Run을 만들 때 사용자가 동의하면 `run-create --auto-continue`를 사용한다. 기본값은 꺼짐이다. Codex `exec`, Claude CLI `stream-json`, Grok Build `stream-json`, agy print 워커가 지원된다. Claude, Grok Build, agy의 자동 재개는 링크된 worktree에서 사용한다. 질문과 완료 후 후속 작업은 `begin`으로 연다. Claude Desktop, agy, Cursor 편집기, Grok Build 코디네이터에서는 각 호스트의 기존 절차를 사용한다.

1. `begin`으로 첫 턴을 연다. 기존 brief를 비공개 파일에 저장한다. 호스트 실행 승인을 받은 셸에서 `worker-turn`을 시작한다. 각 승인된 검사 명령을 `--verify-command`로 전달한다.

   ```sh
   "$python" "$script" --db "$db" worker-turn "$dispatch" --turn 1 --host-approved \
     --brief-file "$brief_file" --verify-command "$approved_check"
   ```

   Claude에는 아래 [Claude CLI 절차](#claude-worker)의 도구 허용 규칙을 항목별로 `--claude-allow-tool`로 전달한다. 거부 규칙은 `--claude-deny-tool`, 실행 설정 파일은 `--claude-settings`로 전달한다. `cursor` 워커는 아래 [Grok Build 권한 절차](#cursor-worker)를 따른다. Task에 `--model` 또는 `--effort`가 지정되어 있으면 래퍼가 워커별 CLI 플래그(`claude`·`agy`는 `--model`/`--effort`, `codex`는 `--model`/`-c model_reasoning_effort=<JSON 문자열>`, `cursor`는 `--model`/`--reasoning-effort`)를 시작과 재개에 함께 전달하고 컨텍스트 해시에 포함한다. 토큰으로 재개할 때 래퍼가 기존 검사 명령과 워커 실행 설정을 재사용한다. 질문에 답해 `begin`으로 후속 턴을 열 때도 `worker-turn`에 새 턴 번호, brief 파일, 실행 설정을 전달한다.

2. `worker-reconcile "$dispatch" --turn 1`로 PID와 종료를 조정한다. 래퍼가 실제 종료 코드와 두 스트림의 EOF를 기록한다. `status`의 `worker_exits`에서 판독 결과와 증거 디렉터리를 확인한다. exit 0, 현재 세션의 정상 결과, 완료 보고·질문·권한 차단·오류가 없는 미완료 턴에 예약이 생긴다. stderr의 일반 경고는 정상 결과를 유지한다. 예약은 Task와 worktree를 보유하고 실행 슬롯을 돌려준다.

   질문 답변이나 완료 후 지시로 `begin`한 턴에서 `worker-reconcile`이 자식 미생성을 확인하면 `incomplete`로 닫고 슬롯을 반환한다. 중단 또는 포기를 기록한 경우에는 각각 `stopped` 또는 `abandoned`로 닫는다. 생성 여부가 불명확하면 슬롯을 계속 보유한다.

3. `wait` 또는 `status`의 `due_resumes`를 읽는다. `ack`는 이벤트 커서만 옮긴다. 다른 깨우기 이벤트가 없어도 Dispatch의 종료로 Run 슬롯이 비면 `wait`가 해당 `exited` 이벤트를 반환한다. 기한이 된 예약이 있으면 `due_resumes`에 함께 표시한다. 코디네이터를 다시 열었으면 `status`의 예약과 호스트 기록을 먼저 확인한다.
4. 직전 턴의 커밋, PR, 게시 결과를 신뢰할 수 있는 기록과 대조한다. 승인된 호스트 셸을 사용할 수 있고 외부 작업의 중복 위험을 확인했으면 예약의 `confirmed_head`로 시작을 취득한다. `worker-turn`은 기존 승인을 적용한 실제 호스트 셸에서 실행한다.

   ```sh
   "$python" "$script" --db "$db" resume-same "$dispatch" --turn "$from_turn" \
     --claim "$coordinator_instance" --host-approved --confirmed-head "$checked_head" --side-effects-checked
   "$python" "$script" --db "$db" worker-turn "$dispatch" --turn "$next_turn" \
     --host-approved --token "$claim_token"
   ```

   외부 작업을 확인할 수 없으면 `resume-same --defer side-effects-unconfirmed`을, 호스트 승인이 없으면 `--defer host-approval-required`를 기록한다. 취득한 뒤 실제 셸 승인이 거절되면 시작 허가 전에 `--release-token "$claim_token"`으로 반환한다. 보드와 `status`에서 조치 사유를 볼 수 있다.

5. `worker-reconcile "$dispatch" --turn "$next_turn"`로 새 턴을 조정한다. [수동 재개의 픽업 절차](#codex-워커의-수동-재개)와 같은 시작 토큰과 종료 확인을 적용한다. 첫 자동 시작 허가에서 1회가 차감된다. 다음 정상 미완료는 사용자 차례로 보낸다. 시작 전 예약은 최초 예약 후 24시간에 만료된다.

### 워커 사용 한도

`worker-reconcile`은 실제 종료와 stdout·stderr의 EOF를 확인하고 현재 턴의 최종 결과를 판독한다. 후보 신호와 사용자 조치 사유는 보드와 `status`에서 확인한다. `usage_limit`은 `worker_exits`에 표시되며 Codex는 `codex_exits`에서도 확인할 수 있다. 완료 보고, 질문, 취소, 호스트 승인 차단의 우선순위는 기존 절차를 따른다. 한도 확인이 필요하면 같은 계정·제공자·모델 버킷의 상태를 확인하고 자연 리셋 뒤 기존 호스트 승인 절차로 이어간다.

| 워커 | 사용 한도 자동 예약 | 보드에서 확인할 내용 |
| --- | --- | --- |
| Claude | 꺼짐 | 기존 `json` 런처의 실패는 수동으로 처리한다. 단계 2의 `worker-turn` 스트림에서 현재 턴의 최종 429와 일치하는 구조화 창이 있으면 후보로 표시한다. |
| Codex | 꺼짐 | `exec --json`의 날짜·분 단위 현지 시각은 안내에 사용한다. App Server의 같은 계정·제공자·모델 버킷 재조회는 어댑터 계약과 fixture로 검증했다. |
| Grok Build (`cursor`) | 꺼짐 | `grok usage --json`에서 플랜의 사용률과 리셋 시각을 확인한다. 이 조회는 실패 턴의 계정이나 모델 버킷을 확인하지 못한다. |
| agy | 꺼짐 | 초기화 API의 HTTP 429는 시작 오류다. 구독 한도 신호와 리셋 시각은 미검증이다. |

마스킹한 정상·모의 fixture를 통과했다. 실제 CLI 한도 신호 확인은 네 CLI 모두 자연 발생한 headless 실패 기록 0건이다. 자동 예약 활성 워커는 0개다. 활성화하려면 지원 버전의 자연 발생 headless 실패를 출력, 인증 유형, 관찰 시각, 종료 코드와 함께 마스킹해 보관한다. 해당 워커·버전·신호를 [허용 목록](../skills/team-up/scripts/team_up_limits.py)에 등록하고, 실제 실패 턴에 계정·제공자·모델 버킷을 연결할 수 있는 호스트 어댑터를 검증한다. Claude 계정의 기존 `json` 런처에 적용하려면 스트림의 세션 ID와 권한·종료 결과 보존부터 검증한다.

활성화된 워커의 예약은 `--auto-continue` Run에서만 생긴다. 차단 중인 창의 가장 늦은 절대 리셋에 15~60초를 더한다. 최초 예약의 24시간 절대 마감과 Dispatch 전체 자동 시작 허가 3회를 적용한다. 정상 미완료 시작 허가는 그중 최대 1회다. 계정별로 같은 DB의 여러 Run에 걸쳐 사용 한도 재개를 한 번에 하나만 시작한다. 재개한 턴이 다시 차단되면 해당 계정의 나머지 예약도 각 모델 버킷에서 다시 확인한다. 운영 중 DB가 분리된 경우 직렬화 범위는 각 DB다.

기한이 된 예약은 시작 취득 및 실제 기동 허가 시 계정·버킷의 차단 상태를 다시 읽는다. 아직 차단돼 있고 유효한 새 시각이 있으면 기존 마감 안에서 예약을 옮긴다. 차단 근거 또는 리셋이 누락됐거나 상충하거나, 이미 지났거나 24시간을 넘으면 수동으로 처리한다. 인증·결제·추가 크레딧 조치 또는 계정·모델 변경도 사용자 차례다. 재조회가 없는 워커는 정확한 절대 리셋과 변경 없는 계정을 확인하고 해당 신호 정책에서 명시적으로 승인한 경우에 한해 첫 시작을 검토한다. 시작 취득, 기동 승인, 슬롯, 취소는 [자동 재개](#정상-미완료-턴-자동-재개)의 절차를 사용한다.

### agy coordinator

Use an interactive agy session started directly by the user in the main checkout of the target repository.

```sh
agy
```

Use the same DB commands as the Claude and Codex hosts. Open the Run with `init`, `run-create`, and `task-create`. Dispatch workers with `reserve`, `begin`, and `started`. Track work with `wait`, `ack`, `status`, `turn-ended`, and `exited`. Finish with `delivered` and `cleanup`.

Use the worker procedures below for Codex, Claude, Grok Build, or agy Tasks. Side sessions and `Agent` with `isolation: worktree` are available only in the Claude desktop app's Code tab.

Launch workers as background shell jobs. Save each worker's execution handle, PID and process start identity, and output and exit-status file paths. Poll with `wait <run-id> --timeout 30` and the saved handles. After each return, reconcile questions, `done` reports, and exits, then pass the returned cursor to `ack`. Record `exited` only after confirming the actual exit code. There is no host notification; worker completion does not start a new coordinator turn.

Keep the coordinator turn active while workers run when possible. If you end the turn, save the coordinator's conversation ID and have the user resume it explicitly.

```sh
agy --conversation "$coordinator_conversation_id"
```

Name the Run ID and absolute DB path when picking up. On restart, check `status`, verify each worker using its saved PID and process start identity, and read its saved output and exit-status files to reconcile reports and confirmed exits. Keep the slot reserved while liveness is unknown.

### Cursor coordinator

Use the Cursor editor Agent chat or start interactive Grok Build with `grok --cwd "$repo"` in the target repository.

Use the same DB commands as the Claude, Codex, and agy hosts. Open the Run with `init`, `run-create`, and `task-create`. Dispatch workers with `reserve` and `begin`. Launch `cursor` with `worker-turn` and use `worker-reconcile` to record its session and exit. Use `started`, `turn-ended`, and `exited` for workers managed without the wrapper. Track work with `wait`, `ack`, and `status`. Finish with `delivered` and `cleanup`.

Launch `claude`, `codex`, `cursor`, and `agy` workers as background shell jobs in the prepared worktree. Save each worker's PID and process start identity, and the paths of its output and exit-status files. Poll with `wait <run-id> --timeout 30`. After each return, reconcile questions, `done` reports, and exits, then pass the returned cursor to `ack`. Record `exited` only after confirming the actual exit code. There is no host notification. Worker completion does not start a new coordinator turn.

Background shell job survival in the Cursor editor agent is unverified.

Keep the coordinator turn active while workers run when possible. If you end a Grok Build turn, save its session ID. In the target repository, `grok sessions list` lists recent sessions. Resume the coordinator session and name the Run ID and absolute DB path. In the Cursor editor, reopen the saved Agent chat.

```sh
grok --cwd "$repo" --resume "$session_id"
```

On restart, check `status`, verify each worker using its saved PID and process start identity, and read its saved output and exit-status files. Keep the slot reserved while liveness is unknown.

## Record a gate decision

Map a clear user approval to `gate <run-id> <name> --decision approve` and a clear rejection to `--decision reject`. Put the user's explanation in `--note <text>`. Ask for clarification if the answer gives neither decision. Leave the gate undecided while you wait.

A rejected Task stays blocked. If the user later approves the same gate, record `--decision approve` and check the Task's other prerequisites before reserving. This lets the user revisit a decision without recreating Tasks or dependencies. Approval is final for that gate because dependent work may already have started.

## Reserve before launching

Use `reserve <run-id>` to check Task dependencies, decision gates, and slot capacity. Use `--task <task-id>` when selecting a specific Task. The command returns `null` and exits with code 0 if no slot or eligible Task is available. Launch only when the command returns a Dispatch. Keep its Task ID, Dispatch ID, and attempt number.

Use a distinct linked worktree and branch for each worker that edits. For CLI workers and desktop side sessions, reserve the intended path and branch with `--worktree` and `--branch`. Create that worktree from the appropriate base revision and verify it against `git worktree list --porcelain`. For a host-created worktree, use `register` to record the assigned path and branch as soon as they become available. Use the [main checkout review procedure](#review-the-live-patch-in-the-main-checkout) when a Task needs the user's uncommitted changes.

Call `begin <dispatch-id>` immediately before starting or resuming the worker. Use the returned turn in the brief and in later host reports. Use `started --runtime <handle>` to save the process or tool handle. For a PID, include its process start identity. Save `--session <id>` when the host returns it. If the coordinator stops before recording the handle, leave the slot reserved until you can establish whether the worker started. Use a background shell-tool job or another host-owned handle that can observe the process exit. Save each worker's output under the state directory with the Dispatch ID and turn in the filename.

### Worker brief

Give each worker a filled-in brief. Include the exact commands with concrete paths and IDs.

Use `note <run-id> <text>` as coordinator to record decisions, conventions, and pitfalls that apply across Tasks. Use `status <run-id>` to read all notes. Paste the `notes` text returned by `begin` into the brief for each turn. It contains the latest notes first and marks truncation at 4 KiB.

```text
Run: <run ID>
Task: <task ID>
Dispatch: <dispatch ID>
Turn: <turn number>
Worktree and branch: <absolute worktree path and branch>
Goal: <deliverable>
Run notes: <notes from begin>
Edit only: <paths>
Verify: <exact commands, one per shell call, and expected evidence>
Diff: <exact read-only Git commands for the editable paths>
State DB: <absolute DB path>
Python: <selected executable>
Script: <absolute script path used in the commands>

Run each supplied command in its own shell call from the assigned worktree.
Report the step count once you have a plan. Send one progress line whenever the step changes.
Keep the command prefix exactly as supplied. If a required tool call is denied,
record a question naming the denied tool and path or command. Record any blocking
question once and end the turn.
Finish with a done report containing the full result and verification evidence.
If you changed code, run the supplied Git commands after verification and copy
the Git patch output verbatim into the evidence's diff field. If you edit again,
rerun verification and capture the new patch.
Leave Git staging, commits, and delivery to the coordinator.
```

For Claude, use unquoted Python, script, and DB paths with no spaces or shell metacharacters. If a path needs quoting, use a shell-safe wrapper or symlink path to the same executable, script, or DB. Use the exact same Python and script prefix in the Claude Bash allow rule. Give Claude one command per Bash call. Leave out `cd`, `&&`, and pipes. For Codex, quote paths as needed for its shell.

Supply a status command and a diff against `HEAD` scoped to the Task's editable paths. For each planned new file, supply a separate `git diff --no-index` command against `/dev/null`. Exit code 1 from that command means it found differences. If the worker needs a diff command for another untracked file, have it record a question with the path. Check the path against the Task's edit scope before adding the command to the follow-up brief. Omit the `Diff` line for read-only Tasks.

Use the following commands as examples for the brief. Replace the evidence JSON with the worker's full result. Use `status: "failure"` for a failed result. Use `changed_code: false` for a result with no code changes.

```sh
/opt/python/bin/python3 /opt/team-up/team_up.py --db /var/tmp/team-up/state.db heartbeat 12 --turn 1
/opt/python/bin/python3 /opt/team-up/team_up.py --db /var/tmp/team-up/state.db progress 12 --turn 1 --step 1/3 'Inspect the existing migration'
/opt/python/bin/python3 /opt/team-up/team_up.py --db /var/tmp/team-up/state.db record 12 --turn 1 'Which path should I use?'
/opt/python/bin/python3 /opt/team-up/team_up.py --db /var/tmp/team-up/state.db done 12 --turn 1 --evidence '{"status":"success","result":"Full result with test output","verification":[{"command":"/usr/bin/python3 -m unittest","exit_code":0,"location":"completion report result"}],"changed_code":true,"diff":"<Git patch output encoded as a JSON string>"}'
/opt/python/bin/python3 /opt/team-up/team_up.py --db /var/tmp/team-up/state.db done 12 --turn 1 --evidence-file /var/tmp/team-up/evidence-12-t1.json
```

Use `progress <dispatch-id> --turn N [--step k/n] <text>` during the active running turn. Use `1 <= k <= n` and at most 200 characters of text. Omit `--step` to keep the reported step and total. Each report refreshes the heartbeat and records a `progress` event. `wait` continues waiting for an actionable event or its timeout. `begin` clears the prior turn's progress.

Use one terminal path per turn. A worker that records a blocking question ends the turn instead of running `done`. Preserve the worker log and Git patch before cleanup.

### Codex worker

From a coordinator-owned background job, run the command below. Save the JSONL stream and the exit status separately. Read `thread.started` as the stream arrives and save its `thread_id` with the worktree and execution handle.

```sh
codex exec --json -C "$worktree" -s workspace-write --add-dir "$state_dir" - < "$brief_file"
```

For a follow-up, wait for the current process to exit and verify the recorded worktree and branch. Use the exact saved thread ID. Reapply both sandbox flags.

```sh
codex exec -C "$worktree" -s workspace-write --add-dir "$state_dir" \
  resume --json "$thread_id" - < "$brief_file"
```

Record `turn.completed` or `turn.failed` with `turn-ended` when observed. After the host confirms process exit, call `exited` with the actual exit code. Check the DB for a `done` report before treating the Task as complete.

If you missed the thread ID and the Dispatch is `turn-ended`, `waiting`, or closed with a completion report, read `thread.started` from the saved JSONL. Fill the missing ID for the current turn with `started <dispatch-id> --turn <turn> --session <thread-id>` before resuming.

### agy worker

Create a Task with `--worker agy` and reserve a linked worktree. After `begin`, save the brief to a private file and start `worker-turn` as a coordinator-owned background job from an approved host shell.

```sh
"$python" "$script" --db "$db" worker-turn "$dispatch" --turn "$turn" \
  --host-approved --brief-file "$brief_file"
```

The launcher runs the official `agy` binary from the assigned worktree. It passes the brief as one `-p` argument, closes stdin, and sets `--output-format stream-json` and `--print-timeout 1800s`. It sets `--sandbox --disable-slash-commands --mode accept-edits`, uses `proceed-in-sandbox` for shell commands, and grants state-directory writes with a session-scoped `write_file` rule. It adds the state directory, team-up script directory, and Git common directory with `--add-dir`. Use a worker with verified read-only permissions for [main checkout reviews](#review-the-live-patch-in-the-main-checkout).

Run `worker-reconcile "$dispatch" --turn "$turn"` with the same Python, script, and DB prefix to record the runtime and confirmed exit. The wrapper reads `conversation_id` from the `init` event and saves it as the session ID on exit. Check the final result, permission denials, worktree effects, and DB reports before delivery. agy can return code 0 when a tool was denied. Exit 0 is also a normal result when a recovered tool error is followed by `result.status` `SUCCESS`. A recovered tool error is a `step_update` with `step_type` `tool` and `error.type` `TOOL_ERROR` whose message does not contain `permission check failed` or `permission denied`.

Before reusing a conversation ID, require a canonical UUID (`str(uuid.UUID(s)) == s`) and a local file `~/.gemini/antigravity-cli/conversations/<id>.db` or `<id>.pb`. If `conversation_summaries.db` exists, open it read-only with a `file:<db>?mode=ro` SQLite URI and read that conversation's row. Refuse the resume when `killed` is true or `workspace_uris` does not contain the resolved worktree URI. A missing row, `sqlite3.Error`, or a schema mismatch leaves the file check as the only gate.

The resume context hash reads `~/.gemini/antigravity-cli/settings.json` as sorted JSON of these policy keys only: `agentMode`, `allowNonWorkspaceAccess`, `contextWindow`, `customModelsConfig`, `disableSlashCommands`, `enableTerminalSandbox`, `gcp`, `model`, `modelProvider`, `orchestrator`, `permissions`, `sandboxProxy`, `toolPermission`, `useG1Credits`. Broken JSON is an error. The worktree `.gemini/settings.json` stays a raw-text hash. The hash also covers `GEMINI_API_KEY`, `GOOGLE_GEMINI_BASE_URL`, `GOOGLE_APPLICATION_CREDENTIALS`, and `CLOUDSDK_CORE_PROJECT`.

For an answered question or an instruction on a completed Dispatch, confirm the process exited and run `begin` again. Pass the new turn and brief to the same launcher. The launcher uses `--conversation <id>` and repeats all session flags.

| Exit | What to check |
| --- | --- |
| 0 | A structured `SUCCESS` is a normal result, including one after a recovered `TOOL_ERROR`. A permission denial is not. Check the DB reports. |
| 1 | A first turn without a conversation ID counts as a failed start. Confirm the exit before `retry`. An initialization HTTP 429 is a start error. |
| 2 | Check stderr for an invalid flag or argument. |
| 3 | The print deadline elapsed (`print-timeout`). Do not schedule automatic resume. The board keeps the Task on 내 차례 as `출력 시간 초과 · 확인 필요`. |

Check `AGY_ERROR` diagnostics in the saved stderr. The wrapper records both streams. A permission denial, `AGY_ERROR`, a conversation ID mismatch, and `print-timeout` do not schedule automatic resume. Question and completion follow-ups still start with `begin`. On macOS, agy 1.5.20 wrote to the state DB from a linked worktree and resumed the same conversation after an answer. Automatic resume of one normal incomplete turn is supported on a linked worktree. Timeout recovery stays manual and unverified. Usage-limit auto-reservation stays off.

### Claude worker

- On a user turn in the Claude desktop app's Code tab, prefer the host's `start_session` side session in the prepared worktree. Store its session ID. On a question, confirm that the current turn is idle before recording its exit and keep the session open for the answer. Send the follow-up to that exact session. When the Dispatch finishes, use the host's session state and stop controls to verify shutdown before releasing the slot. For a preserved session, confirm that team-up's execution has ended and leave the idle session open.
- On a notification or session-message turn in the Claude desktop app's Code tab, use `Agent` with `isolation: worktree` or start a Codex worker for a compatible Task. Use the host-returned Agent ID and worktree. If the host discards a worktree or offers no way to resume the same Agent, report that blocker and confirm shutdown before considering a retry. On these turns a desktop side-session card needs a user action to start.
- For a Claude CLI worker, set `python` and `script` to the exact unquoted paths in the brief. Build the `--allowedTools` list from the worker's DB command prefix, the Task's `Edit only` paths, and its `Verify` and `Diff` commands. Add one exact `Bash(<command>)` rule for each supplied command under `Verify` and `Diff`. Claude print mode denies `--evidence "$(cat file)"`; give Claude workers `done <id> --turn <turn> --evidence-file <path>` and allow that exact command prefix. Leave out edit and diff rules for read-only Tasks. If Claude's Bash sandbox is enabled, include the absolute state directory in `sandbox.filesystem.allowWrite` on launch and resume. Save the returned `session_id`.

In `claude -p`, `--allowedTools` accepts path-scoped `Edit` rules that cover both `Edit` and `Write`. Use paths relative to the worker's worktree, such as `Edit(./src/**)`. For an absolute path, use `Edit(//path/to/worktree/src/**)`. [Print-mode allow rules](https://code.claude.com/docs/en/headless#create-a-commit) [File permission patterns](https://code.claude.com/docs/en/permissions#read-and-edit)

For a Task with `Edit only: greet.py, test_greet.py` and `Verify: /usr/bin/python3 -m unittest`, give the worker the commands below. Each line is a separate Bash call. Run the last two commands only for the respective files listed as untracked (`??`) by status.

```sh
/usr/bin/python3 -m unittest
git --no-optional-locks status --short --untracked-files=all -- greet.py test_greet.py
git --no-pager diff --no-ext-diff --no-textconv --binary HEAD -- greet.py test_greet.py
git --no-pager diff --no-index --no-ext-diff --no-textconv --binary -- /dev/null greet.py
git --no-pager diff --no-index --no-ext-diff --no-textconv --binary -- /dev/null test_greet.py
```

Use these rules in Bash or Zsh.

```sh
allowed_tools=(
  "Bash($python $script:*)"
  "Edit(./greet.py)"
  "Edit(./test_greet.py)"
  "Bash(/usr/bin/python3 -m unittest)"
  "Bash(git --no-optional-locks status --short --untracked-files=all -- greet.py test_greet.py)"
  "Bash(git --no-pager diff --no-ext-diff --no-textconv --binary HEAD -- greet.py test_greet.py)"
  "Bash(git --no-pager diff --no-index --no-ext-diff --no-textconv --binary -- /dev/null greet.py)"
  "Bash(git --no-pager diff --no-index --no-ext-diff --no-textconv --binary -- /dev/null test_greet.py)"
)
(
  cd "$worktree" || exit
  claude -p --output-format json \
    --allowedTools "${allowed_tools[@]}" -- "$brief"
)
```

Resume in the same worktree. Reapply the rules for the follow-up brief.

```sh
(
  cd "$worktree" || exit
  claude -p --output-format json --resume "$session_id" \
    --allowedTools "${allowed_tools[@]}" -- "$brief"
)
```

After each turn, the coordinator must check JSON `permission_denials` and the corresponding DB writes, even if Claude exits with code 0. A denial that blocks the Task becomes a worker question. If the denial also prevents the worker from recording its question, use the saved JSON to identify the blocker. Preserve the JSON output in the worker log and resolve the permission issue before resuming.

### Cursor worker

Use `cursor` as the Task's worker type and install the official `grok` binary on the coordinator's PATH. Sign in with `grok login`. Finish any active legacy Cursor turns with their original launcher before updating. Existing Cursor CLI session IDs cannot be resumed by Grok Build. Use a fresh Dispatch for the Task.

Review the prepared worktree's Grok configuration and hooks before authorizing its launch. Add the worker's approved commands to `.grok/config.toml` at the worktree root. Keep per-Dispatch rules out of the patch with `/.grok/config.toml` in the Git common directory's `info/exclude`. Keep the evidence file in the worktree at an excluded path for `done --evidence-file`.

```toml
[permission]
allow = [
  "Bash(/absolute/python /absolute/team_up.py --db /absolute/run.db *)",
  "Bash(git --no-optional-locks status *)",
  "Bash(git --no-pager diff *)",
  "Bash(scripts/verify)",
]
```

Use the exact absolute Python, script, and DB paths from the worker brief. Narrow the allow rules to the approved commands for the Task. A matching deny rule takes precedence. Grok Build also loads trusted `.claude/settings.json` permission rules. In the local probe, neither trust nor an allow rule in `.cursor/cli.json` approved a shell call.

Run `worker-turn` after `begin` and use `worker-reconcile` after the shell job exits. The launcher uses the following invocation in the assigned worktree. `--trust` loads the reviewed project rules. The CLI uses its own login and applies any configured OS sandbox.

```sh
grok --cwd "$worktree" --trust --permission-mode dontAsk --no-memory \
  --output-format stream-json -p < "$brief_file"
```

For a follow-up use the same worktree and add `--resume "$session_id"` before `-p`. The wrapper supplies the saved session ID. Use the normal [automatic resume procedure](#정상-미완료-턴-자동-재개) for an opted-in Codex CLI Run.

Grok Build 2.0.6 (945b2101f8a1, public 1.0.97, unified) emitted `system.init` with a UUID in `session_id`. `tool_call.started` and `tool_call.completed` carried the same session and call IDs. The final `result.success` had `is_error: false`. An explicit deny produced `tool_call.function.result.error.rejected: true` even when the CLI ended with a successful result and exit 0. A call requiring interactive approval produced the same rejection and a `permission required:` diagnostic when no final result was emitted. An unknown resume ID failed with exit 1 and `Error: No session found with ID:`.

The saved session state is under `~/.grok/agent-host/sessions/<uuid>/` or the equivalent directory under `GROK_HOME`. The wrapper checks `session.sqlite` and the worktree in `meta.json` before resume. It also checks the execution settings, including permission rules, remembered grants, sandbox profiles, hook definitions, and the file named by `GROK_CONFIG_PATH`. Each launch explicitly trusts the reviewed worktree, so changes to the shared folder trust registry do not invalidate an otherwise identical launch. A resumed turn keeps the original `session_id` and prior context. A successful turn with a rejected tool call cannot auto-resume.

Tool approvals and OS sandbox policy apply independently. The `workspace` sandbox applies filesystem restrictions, so check that the approved profile permits the external state DB and its SQLite sidecar files before launching. Under a Codex shell that already had an OS sandbox, Grok Build refused to apply its own `workspace` profile and exited 1. The same profile initialized from a host shell outside that sandbox. [Grok Build sandbox profiles](https://github.com/xai-org/grok-build/blob/main/crates/codegen/xai-grok-pager/docs/user-guide/18-sandbox.md)

Use the Codex or Claude procedure for `review-main` placement.

## Review the live patch in the main checkout

Reserve a read-only Task with `reserve <run-id> --task <task-id> --review-main --worktree "$review_checkout" --branch "$review_branch"`. Use the primary checkout's absolute physical path and current branch. Set `state_dir` to a dedicated directory outside any Git checkout, with no overlap with the review checkout or its Git directory. Use an absolute DB path in that directory and save the brief and worker logs there.

Use CLI workers for this placement on every coordinator host. From a Codex coordinator, request escalation for the launch and resume commands below with their review permissions intact. Give the worker `git -C "$review_checkout" --no-optional-locks status --short --untracked-files=all` and `git -C "$review_checkout" --no-pager diff --no-ext-diff --no-textconv --binary HEAD` with concrete paths in the brief. Tell the worker to read the live files and report findings with `changed_code: false`. Use `record` for a blocking question and the same session ID for the next turn.

For Codex CLI 0.170.0, set a permission profile on both launches. It grants read access and gives SQLite write access to the state directory, including its WAL and shared-memory files. The built-in `read-only` mode blocks the DB write. Start Codex from the state directory so it does not load the review checkout's project configuration. [Codex permission profiles](https://github.com/openai/codex/blob/rust-v0.170.0/codex-rs/core/src/config/permissions.rs)

```sh
review_profile=$("$python" -c '
import json, sys
state_dir = json.dumps(sys.argv[1], ensure_ascii=False)
print("permissions.team-up-review.filesystem={\":root\"=\"read\", " + state_dir + "=\"write\"}")
' "$state_dir")
codex_review=(
  --ignore-user-config --ignore-rules --skip-git-repo-check -C "$state_dir"
  -c 'approval_policy="never"'
  -c 'default_permissions="team-up-review"'
  -c "$review_profile"
)
codex exec "${codex_review[@]}" --json - < "$brief_file"
codex exec "${codex_review[@]}" resume --json "$thread_id" - < "$brief_file"
```

For Claude Code 2.1.330, supply the Bash sandbox settings inline. Use `denyWrite` for the checkout and Git common directory and `allowWrite` for the state directory. Limit built-in tools to Bash and file reads and load no MCP servers. The example assumes shell-safe paths in the Bash allow rules. Use the same shell-safe path spelling in the brief. The Bash sandbox must be available on the host. [Claude Bash sandbox settings](https://code.claude.com/docs/en/sandboxing)

```sh
review_git_dir=$(git -C "$review_checkout" rev-parse --path-format=absolute --git-common-dir)
review_settings=$("$python" -c '
import json, sys
print(json.dumps({"sandbox": {
    "enabled": True, "failIfUnavailable": True, "allowUnsandboxedCommands": False,
    "autoAllowBashIfSandboxed": False,
    "filesystem": {"denyWrite": sys.argv[1:3], "allowWrite": [sys.argv[3]]},
}}))
' "$review_checkout" "$review_git_dir" "$state_dir")
claude_review=(
  -p --output-format json --restricted --tools 'Bash,Read,Glob,Grep'
  --permission-mode dontAsk --setting-sources '' --settings "$review_settings" --strict-mcp-config
  --allowedTools
  "Bash($python $script --db $db:*)"
  "Bash(git -C $review_checkout --no-optional-locks status --short --untracked-files=all)"
  "Bash(git -C $review_checkout --no-pager diff --no-ext-diff --no-textconv --binary HEAD)"
)
(
  cd "$review_checkout" || exit
  claude "${claude_review[@]}" -- "$brief"
)
(
  cd "$review_checkout" || exit
  claude --resume "$session_id" "${claude_review[@]}" -- "$brief"
)
```

Use the same sandbox rules for each resumed turn. If the required sandbox or tool permissions are unavailable, stop the review and report the blocker. The Bash allow rules are not a write boundary: a later `--db` argument matches the DB rule, so only the sandbox keeps writes out of the checkout. Treat a worker's report of what it ran as unverified and check the command and exit code in the Codex JSONL or the Claude tool log. Compare the working-tree status and patch around delivery. Deliver the findings and verification evidence and record `delivered`. The main checkout is excluded from `cleanup`.

## Process questions and wake events

For ordinary questions, the worker uses `record` and ends the turn. Present unresolved questions to the user. Save the answer with `answer` and include it in the follow-up brief. Use `instruct` to store other follow-up instructions against the same Dispatch before sending them. Resume the same session and worktree after confirming that the previous turn has ended. Include the new turn number in worker commands. A Dispatch waiting for an answer still owns its slot.

Use `instruct <dispatch-id> <text>` to queue instructions during a turn, after `done`, or after confirmed exit. Instructions added during a turn remain pending when that turn reports `done`. To follow up on a completed Dispatch, record its exit with `exited` and call `begin <dispatch-id>` when a slot is available. Use the same session and checkout. Include the pending instructions from `messages` with `kind: "instruction"` and `consumed: 0`, along with the new turn number. A completion in a later turn marks the instructions from its brief consumed. Use the new completion report for delivery. The `completion-followed-up` event retains the previous report.

An unanswered question from a turn that reported `done` is stale and `answer` refuses it. If the user wants the answer acted on, restate it as an `instruct` follow-up. Keep a completed worktree available if a follow-up is pending. For a Dispatch you cannot resume, report the reason and use the stored instructions to brief any replacement.

Use `ask --timeout <seconds>` only when the worker must continue in the same turn. Poll the existing shell job. If the command exits with code 124, end the turn and leave the question in the DB for the next turn. If a host already provides an App Server Plan-mode connection, its blocking `item/tool/requestUserInput` is another same-turn path. Keep the question and answer in the Dispatch record. Use the shell or next-turn workflow for regular `codex exec`.

`wait` returns on a worker `question` or `done` event, or on timeout. Confirm exit through the worker's host notification or by polling its shell session. `turn-ended` and `exited` stay in the DB as coordinator reports and advance the cursor without triggering a wake. Read current state on each return. Process pending questions and reports, reconcile exits, then reserve ready Tasks. Pass the returned cursor to `ack` after processing, even if the event list is empty. A restart can replay unacknowledged actionable events.

If the current turn has no runtime handle, `turn-ended` and `exited` warn on stderr and still save the report. This lets you record a confirmed exit after a missed `started`. An `exited --start-failed` report has no runtime warning.

If worker activity is still expected in the Claude desktop app's Code tab, start `wait <run-id> --timeout 30` as a background Bash job and end the turn. The job's completion wakes the coordinator. In an active CLI coordinator, poll with `wait <run-id> --timeout 30` and reconcile after each return. If the CLI coordinator exits, resume its saved session and name the absolute DB path and Run ID in the prompt. Use `claude -p --resume <coordinator-session-id>` for Claude Code CLI. For Codex CLI, follow the [Codex coordinator pickup procedure](#codex-coordinator). For agy, follow the [agy coordinator pickup procedure](#agy-coordinator). For Cursor, follow the [Cursor coordinator pickup procedure](#cursor-coordinator).

## Follow up on pull requests

1. Record delivery, then register the open PR with `pr-open <dispatch-id> --number <number>`. The default policy is `hold`. Use `--policy manual` when the user plans to merge. A matching glob in the coordinator checkout's `.github/merge-policy` forces `hold`. Put one glob per line and start comment lines with `#`.
2. Use `wait <run-id> --sync-prs 15` to poll GitHub. Check failures and conflicts wake the coordinator. Read the other PR events on the next wake or timeout. GitHub's merged state records the merge for Tasks that depend on it.
3. For a failure, conflict, or any other follow-up on an open PR, queue an `instruct` on the same Dispatch. If the PR is armed, run `gh pr merge <number> --disable-auto` and then `pr-sync <run-id>` before calling `begin`. Call `begin` after the worker exits and a slot frees up. Resume the saved session and publish the reviewed fix. After three fix rounds, bring the remaining failure or conflict to the user. The board puts it under 내 차례.
4. When the user explicitly approves auto-merge, create a new gate dedicated to that PR, such as `merge-pr-<number>`. Record approval with `gate <run-id> <name> --decision approve`, then run `pr-policy <task-id> auto --gate <name>`. Confirm the target branch requires the `verify` check before using `pr-arm <task-id>`. Use `pr-policy <task-id> hold` or `manual` to record a change in the user's decision. Never merge with `--admin`.

When the open PR is armed, `pr-policy <task-id> hold` and `pr-policy <task-id> manual` run `gh pr merge <number> --disable-auto` before they save the new policy. The command writes that `gh` result on stderr. If disabling auto-merge fails, the command exits 1 and leaves the saved policy and `auto_merge` flag unchanged. If disabling auto-merge succeeds and `gh pr view` then fails, the command still saves the requested policy with auto-merge off, writes the view error on stderr, and exits 0.

GitHub can merge an armed PR between polls. If other actors can push to an armed PR, enforce paths requiring approval in GitHub branch protection. Use `hold` for merge queues unless GitHub enforces the same policy, since disabling auto-merge does not remove a queued PR.

## Report progress with the board

When you report progress to the user, run `board <run-id>` and show its output as is. It is read-only and places each Task in one group: 내 차례 (unanswered questions, undecided gates, failed, stopped, or incomplete Dispatches, print timeouts shown as `출력 시간 초과 · 확인 필요`, three start failures, and PRs needing user action), 진행 중 (open Dispatches and ready Tasks marked 대기열), 검토 대기, 머지 중, 막힘 (with `←` naming what the Task waits on), and 완료. When a Task has `--model` or `--effort`, the text and HTML boards show them in parentheses next to the worker name and `board --json` includes `model` and `effort` on that entry. A waiting Dispatch with an unanswered question stays in 내 차례. After you save the answer with `answer`, that open Dispatch is 진행 중 until `begin`. Lead with the 내 차례 items. Use `board <run-id> --json` or `board <run-id> --html` for the same groups, and `status` when you need the raw records.

If you record `stop` while that question is still unanswered, `board`, `board --json`, and `board --html` keep the Task in 내 차례. The fact is `중단 요청됨, 종료 확인 필요`. The Dispatch stays `waiting` and keeps its slot. `answer` is refused while that stop request is recorded. Confirm that the worker is gone, then run `exited <dispatch-id> --turn <turn> --code <code> --stopped`. The Dispatch closes with outcome `stopped` and the slot is free.

Running Dispatches show their reported step and text, worktree diff stats, last update time, and a stall marker after 30 minutes without a heartbeat or progress report. The coordinator counts changes against `HEAD` and includes untracked files. Binary files contribute zero lines.

Running entries in `board --json` include `progress_text`, `progress_step`, `progress_total`, and `progress_at`. Unreported values are `null`. `last_update_at` is the latest heartbeat or progress timestamp in UTC, and `stalled` is a boolean. `diff_stats` contains `files`, `added`, and `deleted`, or is `null` when the worktree is unavailable.

Run `board <run-id> --html [<path>] [--watch <seconds>]` and open the file in the app's browser pane. The default path is `boards/run-<run-id>.html` next to the State DB. Omit `--watch` to write the file once.

Use a positive whole number with `--watch` to keep the board current. When every Task is in 완료, the watch stops and leaves a final page without refresh. Ctrl+C stops the watch and saves the current board without refresh. At the end of the Run, report the board path to the user. Delete the file only after the user confirms.

## Stop or retry

- Treat an overdue heartbeat as a prompt to inspect the saved handle and start identity. Check the host or supervisor for current liveness. Keep the slot and worktree reserved while liveness is unknown.
- Use `stop` to record a request. Ask the host to stop only the worker owned by that Dispatch. After confirmed termination, run `worker-reconcile` for a wrapper turn with a host exit report, or record `exited --stopped` with the current turn and exit code for a direct launch. If the user abandons an active assignment, use `abandon --reason` and confirm shutdown. Abandoning a Dispatch before its exit is recorded takes precedence over its completion report. A dependent Task with `--after` still needs a successful completion.
- If a wrapper fails to create a child, use `worker-reconcile` with the current turn. It returns the slot after confirming that the journal records `created: false` and there is no runtime record. For a failed direct launch on the first turn, use `exited --start-failed` after confirming there is no live worker. Use `retry` on a failed or incomplete Dispatch only after confirmed termination. The new Dispatch records the previous ID as `retry_of` and increments the attempt number. For linked placements, give the replacement a new worktree and preserve any undelivered work in the old worktree. For a main checkout review, leave out the worktree options to reuse the recorded placement and apply the review permissions again. Defer retries for permission or installation failures until the cause changes.
- After three start failures for a Task, report the cause to the user. Use `retry <dispatch-id> --override` only when the user confirms the cause has changed and instructs you to retry. The override allows one attempt and records a `retry-override` event.
- A turn event or process exit alone does not complete a Task. A normal turn that records a question stays available for an answer. A worker that exits without a report or a resumable question leaves the Task incomplete.

## Deliver and clean up

1. After confirming worker exit, read the completion report and check the branch and verification evidence. Check the full worktree status against the Task's edit scope. For working-tree changes, rerun the brief's Git commands and compare their patch output with the worker's report before staging. Deliver the branch, commit or diff, and verification evidence to the user and record delivery. For PR delivery, hand off to [ship-it](ship-it.md) when the user invokes it. For a merge dependency, confirm the required `verify` check passed and the specified default branch contains the needed change before recording the merge.
2. Use `takeover` or `keep-open` before handing control to the user. Preserve the session and worktree in either case. Once the user takes over, stop sending instructions to the worker. Keep tracking the active turn until the host confirms it ended.
3. Use `cleanup` to list linked worktree candidates with confirmed exit and recorded delivery. Pending instructions block cleanup until consumed or the Dispatch is abandoned. Retain worktrees without a report for manual reconciliation. Before removing a candidate, confirm team-up ownership and worker exit. Recheck the recorded path and branch against Git. Check `git status --porcelain --untracked-files=all` in the worktree and confirm all results are delivered. Skip any worktree with changes, an unknown worker state, or a preservation request. If the host already removed the worktree, reconcile that with Git instead of substituting another path.
4. Use regular `git worktree remove` after the checks pass. Preserve the branch, durable evidence, and DB. Delete the DB only on an explicit user request.

## Limits

Run on a single machine in one local repository. Keep the coordinator's watch scoped to one Run. Coordination in the Codex Desktop app and Codex App Server is unverified and unsupported. Codex shell-session survival across coordinator exit, maximum Codex shell wait, CLI background `wait` auto-wake, and live desktop takeover of external Codex threads remain unverified. agy auto-wake (background task wake, timers, `/swarm`, and `agy acp`) is unverified. In agy, Auto mode without `--sandbox` can bypass the command sandbox. Independent worker limits and WAL lock wait with dozens of workers also remain unverified. For the Orca migration, the user controls when to disable `~/.agents/skills/orchestration`.

Use official, unmodified `claude`, `codex`, `grok`, and `agy` binaries. team-up never reads, copies, or passes another tool's credentials. Each tool signs in through its own login. One user runs team-up on that user's own repositories. Do not use shared accounts. `run-create --claude-slots` caps concurrent Claude workers. The default is 2 and the maximum is 3. See Terms basis in the README Team-up section. Background shell job survival in the Cursor editor agent is unverified.
