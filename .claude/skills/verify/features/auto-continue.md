# Run 동의에 따른 자동 재개

[verify 스킬](../SKILL.md)의 launch, doctor, cleanup 절차로 일회용 저장소와 DB를 사용한다.

```sh
.claude/skills/verify/scripts/sandbox.py drive "$sandbox" auto-continue
```

합성 워커가 Claude CLI, Codex exec, Grok Build stream-json, agy print의 JSONL과 stderr를 내보내고 실제 프로세스로 종료한다. 래퍼와 코디네이터 명령은 저장소의 CLI를 사용한다.

- `agy-question-follow-up.json`에서 여러 줄 brief가 `-p` 인자 하나로 전달되는지 확인한다. 플래그에 `--disable-slash-commands`가 있는지 확인한다. 답변 뒤 같은 대화 ID와 샌드박스 플래그로 새 턴을 연다. 두 번째 정상 미완료 턴이 첫 자동 예약을 만든다.
- `agy-abnormal-exits.json`에서 초기화 HTTP 429, 플래그 오류, 출력 시간 초과, 권한 거부, `AGY_ERROR`, 대화 ID 불일치를 확인한다. 한도 예약과 정상 미완료 자동 예약이 모두 비어 있어야 한다.
- 정상 미완료 여정은 Claude, Codex, Cursor, agy를 포함한다. `normal-*.json`에서 같은 종료 보고를 두 번 반영하고 `ack` 뒤 새 CLI 프로세스로 예약을 찾는다. 두 취득 중 하나만 성공하고 같은 세션으로 T+1을 한 번 시작한다. T+1이 미완료이면 예약이 없고 작업을 사용자 차례로 보낸다.
- agy 재개는 로컬 대화 파일이 없거나, `conversation_summaries`의 해당 행이 `killed`이거나 workspace URI가 다르면 거절된다. 정책 키 해시나 env 키가 바뀌어도 거절된다.
- exit 0이고 복구된 도구 `TOOL_ERROR` 뒤에 `SUCCESS`인 agy 턴은 정상 결과이며 자동 예약을 만들 수 있다.
- `failure-*.json`에서 권한 거부, 중간 오류 뒤 성공, stderr 오류, 한도 실패, exit 1과 빈 stdout, 종료 코드 불일치, 잘린 JSON을 재생한다. 첫 워커 호출만 발생한다.
- `slots-1.json`과 `slots-2.json`에서 각각 Run 슬롯과 Claude 슬롯을 채운다. `wait` 세 번이 타임아웃까지 기다리고 워커를 추가로 부르지 않는다. 슬롯 해제 후 자동 예약을 한 번 취득한다.
- `disabled.json`에서 동의 없는 Run의 `wait` 응답과 타임아웃을 확인한다. `deferred-expired.json`에서 사용자 조치 표시와 만료를 확인한다. `answer-before-exit.json`에서 EOF 전 종료 보고가 실패하고 exit 1 뒤에도 먼저 도착한 답변이 남는지 확인한다. `manual-question-follow-up.json`에서 질문 답변을 수동으로 전달한 턴이 첫 자동 예약을 만들 수 있는지 확인한다.
- `grok-question-follow-up.json`에서 Grok(`cursor`) 첫 실행과 질문 답변 뒤 같은 세션 재개를 확인한다. `grok-approval-blocked.json`에서 권한 거부가 `approval-blocked`로 닫히고 자동 예약을 만들지 않음을 확인한다. `.grok/config.toml`이나 네이티브 세션 파일이 바뀌면 재개가 거절되고, 구 Cursor 저널은 기존 어댑터를 유지하며 자동 예약을 만들지 않는다.
- Claude, Codex, agy의 exit 0 및 성공 이벤트에 stderr 경고 한 줄을 추가한다. 종료 판독은 성공을 유지하고 자동 재개 예약을 만든다.
- 모든 워커에서 Task의 `--model`과 `--effort`가 첫 실행과 재개 명령에 그대로 전달되고 컨텍스트 해시에 반영된다. 예약 뒤 Task의 `model`이나 `effort`가 바뀌면 자동 재개가 거절된다.
- 자동 재개 Run의 두 슬롯을 채우고 `wait --timeout 3600`을 시작한다. 다른 Dispatch가 끝나면 기한이 도래한 예약이 없어도 `exited` 이벤트로 즉시 반환한다. 동의 없는 Run의 같은 `wait`는 계속 대기한다.
- Codex 자동 예약을 만료시키거나 시작 허가 전에 실패시킨다. 같은 턴에서 HEAD와 외부 효과를 확인해 수동 예약을 만든다. 새 토큰으로 같은 세션의 다음 턴을 한 번 실행하고 이전 토큰으로는 실행할 수 없음을 확인한다.
- 첫 턴과 재개 턴에서 `runtime.json`을 쓴 호스트가 `exit.json` 없이 끊기게 한다. `worker-reconcile`은 `runtime-unconfirmed`를 반환하고 슬롯을 보유한다. `stop` 후 기록된 PID와 프로세스 그룹이 사라졌을 때 `exited --stopped`로 턴을 닫고 슬롯을 재사용한다.
- `uncreated-question-follow-up.json`과 `uncreated-completion-follow-up.json`에서 토큰 없이 `begin`한 후속 턴의 자식 생성 실패를 확인한다. `worker-reconcile`은 턴을 `incomplete`로 닫고 슬롯을 반환한다.
- `abandoned-completion.json`에서 워커가 살아 있을 때 `done`과 `abandon --reason`을 순서대로 기록한다. 호스트 종료를 반영한 뒤 결과가 `abandoned`이고 Task의 `completed_at`이 비어 있으며 `--after` 후속 Task 예약이 대기 중인지 확인한다.

실호스트는 일회용 저장소와 절대 DB에서 소량의 일반 요청으로 따로 검증한다. 승인된 Codex 호스트 셸에서 Claude, Codex, Grok Build의 정상 종료와 같은 세션 재개를 확인한다. agy 정상 미완료 턴의 자동 재개를 한 번 확인한다. Claude 권한 거부와 Grok Build 거부 이벤트, Codex 실행 승인 거절 뒤 픽업을 확인한다. 증거에는 판독 결과와 호출 횟수를 기록하고 프롬프트, 계정 정보, 원문 스트림은 가린다.

Grok Build의 실제 첫 실행, 재개, 권한 거부는 [실호스트 여정](grok-live.md)으로 실행한다.
