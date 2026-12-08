# 같은 세션 재개

## Codex 워커의 수동 재개

활성 Codex CLI 코디네이터가 사용자 지시로 실행한다. 자격 증명 환경·세션·worktree·브랜치를 유지한다. 답변·완료 PR 후속은 `begin`, 그 외 호스트는 자체 절차를 쓴다.

1. `begin`으로 첫 턴을 열고 brief를 접근 제한 파일에 둔다. 검사 명령(편집 Task의 경로 제한 Git 검사 포함)마다 `--verify-command`를 주어 승인 셸에서 실행하고 핸들을 저장한다.

   ```sh
   "$python" "$script" --db "$db" codex-turn "$dispatch" --turn 1 --host-approved \
     --brief-file "$brief_file" --verify-command "$approved_check"
   ```

2. `codex-reconcile "$dispatch" --turn 1`로 기동·종료를 조정한다. 래퍼가 종료·두 스트림 EOF를 확인하고 `status`의 `codex_exits`에 세션, 종료 코드, 판독, 증거 경로를 남긴다. exit 0, 현재 턴 `turn.completed`, 저장 세션이 맞는 미완료 턴만 예약하며, 질문·도착 답변이 남으면 질문 경로가 먼저다.
3. 직전 런타임의 커밋·PR·게시를 점검해 증거 부족·중복 위험이면 사용자에게 묻고, 점검한 worktree HEAD로 예약한다. 예약은 Task와 worktree를 보유하고 슬롯을 반환한다.

   ```sh
   "$python" "$script" --db "$db" resume-same "$dispatch" --turn "$from_turn" \
     --confirmed-head "$checked_head" --side-effects-checked
   ```

4. 기존 Codex 호스트 실행 승인이 있어야 취득한다. `--host-approved`는 확인 기록일 뿐 실행 권한은 실제 승인 셸 작업이 준다. 토큰은 비공개 상태 경로에 두고 `codex-turn`도 같은 승인으로 실행한다.

   ```sh
   "$python" "$script" --db "$db" resume-same "$dispatch" --turn "$from_turn" \
     --claim "$coordinator_instance" --host-approved
   "$python" "$script" --db "$db" codex-turn "$dispatch" --turn "$next_turn" \
     --token "$claim_token" --host-approved
   ```

   래퍼는 취소·토큰을 재대조해 새 턴과 시작 허가를 한 번 커밋하고, 그 트랜잭션에서 최신 Run notes, 지시, 이전 답변, 승인된 검사 명령으로 brief를 만든다. 재개 직후 메시지는 미소비로 남는다. 메인 체크아웃 리뷰는 전용 상태 디렉터리와 읽기 전용 Codex 권한 프로필을 쓴다.
5. `codex-reconcile "$dispatch" --turn "$next_turn"`로 저장된 PID·시작 식별자를 등록하고 확인된 종료를 반영한다. 직접 보고하면 재개 턴의 `started`와 `exited --host-evidence`에 같은 `--token`을 준다. 실제 종료·EOF 확인 전엔 일반 `exited`를 쓰지 않는다. 종료 보고는 멱등이다.

픽업 시 `status`에서 예약 소유자와 상태를 본다. 셸 승인이 없으면 허가 전 `resume-same --release-token <토큰>`으로 반환한다(예약은 승인 대기, 토큰은 무효). 허가 전 코디네이터가 끝나면 새 소유자가 `--replace-owner <이전 소유자>`나 `--replace-token <이전 토큰>`으로 취득한다. 허가 전 만료·실패한 예약은 같은 턴 3단계부터 재시도한다. 허가 뒤에는 `codex-reconcile`로 조정해 미생성이면 인계 실패로 닫고, 불명확하면 슬롯·worktree를 보유하고 보드에 확인 필요로 표시한다.

`stop`, `abandon`, `takeover`가 시작 허가 전이면 워커 호출이 취소되고, 뒤면 래퍼가 워커를 중지해 종료 확인까지 인수를 보류한다. 턴별 brief·출력·종료 기록은 DB 옆 접근 제한 디렉터리에 있고, 공유 증거는 프롬프트·원문 출력·비밀 값을 가린다.

`codex-turn`·`worker-turn`이 `runtime.json`을 쓴 뒤 종료 보고 없이 끊기면 `worker-reconcile`이 첫 턴도 `action_reason: runtime-unconfirmed`로 보인다. 사용자가 기록된 PID·프로세스 그룹 소멸을 확인하면 `stop` 후 `exited <Dispatch> --turn <턴> --code <종료 코드> --stopped`로 닫아 슬롯을 반환한다(코드 불명이면 1, 재개 턴은 시작 `--token`도). 래퍼가 실행 중이거나 PID·프로세스 그룹이 남으면 슬롯을 보유한다.

첫 턴의 `stop`·`abandon --reason` 뒤에는 `codex-reconcile`이 호스트 잠금 아래 `exit.json`의 `created: false`와 런타임 기록 부재로 자식 미생성을 확인해 `stopped`·`abandoned`로 닫고 슬롯을 반환한다.

## 정상 미완료 턴 자동 재개

활성 Codex CLI 코디네이터에서 사용자 동의 시 `run-create --auto-continue`로 Run을 만든다(기본 꺼짐). 지원 워커는 Codex `exec`, Claude CLI `stream-json`, Grok Build `stream-json`, agy print이며 Claude·Grok Build·agy는 링크된 worktree에서 쓴다. 질문과 완료 후 후속은 `begin`으로 열고, 다른 코디네이터는 각 호스트 절차를 쓴다.

1. `begin`으로 첫 턴을 열고 brief를 비공개 파일에 둔다. 승인된 검사 명령마다 `--verify-command`를 주어 승인 셸에서 `worker-turn`을 시작한다.

   ```sh
   "$python" "$script" --db "$db" worker-turn "$dispatch" --turn 1 --host-approved \
     --brief-file "$brief_file" --verify-command "$approved_check"
   ```

   Claude에는 [Claude CLI 절차](claude-worker.md#claude-worker)의 도구 허용 규칙을 항목별 `--claude-allow-tool`, 거부 규칙을 `--claude-deny-tool`, 설정 파일을 `--claude-settings`로 준다. `cursor` 워커는 [Grok Build 권한 절차](cursor.md#cursor-worker)를 따른다. Task의 `--model`·`--effort`는 래퍼가 워커별 플래그(`claude`·`agy`는 `--model`/`--effort`, `codex`는 `--model`/`-c model_reasoning_effort=<JSON 문자열>`, `cursor`는 `--model`/`--reasoning-effort`)로 시작·재개에 넘기고 컨텍스트 해시에 넣는다. 토큰 재개는 기존 검사 명령·실행 설정을 재사용하고, 질문 답변 후 `begin`한 턴은 `worker-turn`에 새 턴 번호, brief 파일, 실행 설정을 준다.

2. `worker-reconcile "$dispatch" --turn 1`로 PID와 종료를 조정한다. 래퍼가 종료 코드·두 스트림 EOF를 기록하고 `status`의 `worker_exits`에 판독·증거 경로를 남긴다. exit 0과 현재 세션 정상 결과를 확인한다(stderr 일반 경고 허용). 완료 보고·질문·권한 차단·오류가 없는 미완료 턴을 예약해 Task·worktree를 보유하고 슬롯을 반환한다.

   질문 답변·완료 후 지시로 `begin`한 턴이 자식 미생성이면 `incomplete`(중단·포기 기록 시 `stopped`·`abandoned`)로 닫고 슬롯을 반환하며, 불명확하면 보유한다.

3. `wait`나 `status`의 `due_resumes`를 읽는다(`ack`는 이벤트 커서만 옮김). 깨우기 이벤트가 없어도 Dispatch 종료로 슬롯이 비면 `wait`가 그 `exited` 이벤트와 기한 된 예약(`due_resumes`)을 반환한다. 재시작 시 `status` 예약과 호스트 기록부터 본다.
4. 직전 턴의 커밋, PR, 게시를 신뢰할 기록과 대조해 중복 위험을 확인하고, 승인 호스트 셸이 있으면 `confirmed_head`로 취득해 `worker-turn`을 그 셸에서 실행한다.

   ```sh
   "$python" "$script" --db "$db" resume-same "$dispatch" --turn "$from_turn" \
     --claim "$coordinator_instance" --host-approved --confirmed-head "$checked_head" --side-effects-checked
   "$python" "$script" --db "$db" worker-turn "$dispatch" --turn "$next_turn" \
     --host-approved --token "$claim_token"
   ```

   외부 작업 확인이 안 되면 `resume-same --defer side-effects-unconfirmed`, 호스트 승인이 없으면 `--defer host-approval-required`를 기록한다. 취득 뒤 셸 승인이 거절되면 허가 전 `--release-token "$claim_token"`으로 반환한다. 조치 사유는 보드·`status`에 보인다.

5. `worker-reconcile "$dispatch" --turn "$next_turn"`로 조정한다. 시작 토큰·종료 확인은 [수동 재개](#codex-워커의-수동-재개)와 같다. 첫 자동 시작 허가에 1회 차감된다. 다음 정상 미완료는 사용자 차례다. 시작 전 예약은 최초 예약 24시간 뒤 만료된다.
