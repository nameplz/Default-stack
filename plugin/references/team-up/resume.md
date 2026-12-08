# 같은 세션 재개

## Codex 워커의 수동 재개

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

## 정상 미완료 턴 자동 재개

활성 Codex CLI 코디네이터에서 Run을 만들 때 사용자가 동의하면 `run-create --auto-continue`를 사용한다. 기본값은 꺼짐이다. Codex `exec`, Claude CLI `stream-json`, Grok Build `stream-json`, agy print 워커가 지원된다. Claude, Grok Build, agy의 자동 재개는 링크된 worktree에서 사용한다. 질문과 완료 후 후속 작업은 `begin`으로 연다. Claude Desktop, agy, Cursor 편집기, Grok Build 코디네이터에서는 각 호스트의 기존 절차를 사용한다.

1. `begin`으로 첫 턴을 연다. 기존 brief를 비공개 파일에 저장한다. 호스트 실행 승인을 받은 셸에서 `worker-turn`을 시작한다. 각 승인된 검사 명령을 `--verify-command`로 전달한다.

   ```sh
   "$python" "$script" --db "$db" worker-turn "$dispatch" --turn 1 --host-approved \
     --brief-file "$brief_file" --verify-command "$approved_check"
   ```

   Claude에는 아래 [Claude CLI 절차](claude-worker.md#claude-worker)의 도구 허용 규칙을 항목별로 `--claude-allow-tool`로 전달한다. 거부 규칙은 `--claude-deny-tool`, 실행 설정 파일은 `--claude-settings`로 전달한다. `cursor` 워커는 아래 [Grok Build 권한 절차](cursor.md#cursor-worker)를 따른다. Task에 `--model` 또는 `--effort`가 지정되어 있으면 래퍼가 워커별 CLI 플래그(`claude`·`agy`는 `--model`/`--effort`, `codex`는 `--model`/`-c model_reasoning_effort=<JSON 문자열>`, `cursor`는 `--model`/`--reasoning-effort`)를 시작과 재개에 함께 전달하고 컨텍스트 해시에 포함한다. 토큰으로 재개할 때 래퍼가 기존 검사 명령과 워커 실행 설정을 재사용한다. 질문에 답해 `begin`으로 후속 턴을 열 때도 `worker-turn`에 새 턴 번호, brief 파일, 실행 설정을 전달한다.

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
