# 확인된 워커 사용 한도

일회용 샌드박스에서 `"$helper" drive "$sandbox" usage-limits`를 실행한다. 테스트 워커는 저장된 출력만 재생하고, 시계와 사용량 조회 값은 일회용 설정에서 읽는다. 프로덕션 허용 목록이 빈 상태와 가짜 어댑터에서 승인된 신호가 들어오는 상태를 각각 검사한다.

| 확인 | 증거 |
| --- | --- |
| Claude·Codex의 분류와 보드 표시, Grok Build의 미확인 신호 처리, 기본 자동 예약 0건 | `production-disabled.json`, `commands.jsonl` |
| UTC·현지 시각, 자정, 뉴욕 DST 중복과 누락, 일반 429·경고·중간 재시도·초과 사용·agy 초기화 오류 | `commands.jsonl`의 마스킹 fixture 재생 결과 |
| 복수 차단 창 중 가장 늦은 리셋과 지터, ack 후 기한 조회, 재차 차단, 절대 마감 | `deadline-and-jitter.json` |
| 승인 없는 기동 거부와 취득 반환, 취소 후 중복 기동 방지 | `cancel-and-approval.json` |
| 한 DB의 같은 계정·다른 Run·다른 버킷 경합과 차단 재발 후 각 예약 재조회 | `shared-account.json` |
| 리셋 누락·모순·과거·24시간 초과와 결제·크레딧 및 스냅샷 불일치의 수동 조치 | `invalid-usage.json` |
| 계정·모델·제공자·턴 변경과 전체 시작 한도, 재조회 없이 기동할 수 있는 최초 한 차례의 승인 조건 | `commands.jsonl`, `start-budget.json` |

합성 fixture와 실제 CLI 한도 신호 확인 결과를 각각 보고한다. 자연 발생 headless 실패 기록은 검증 보고서 기준 네 CLI 모두 0건이다. 모의 429 재생은 출력의 형태를 검증한다.

Grok Build의 플랜 사용량은 같은 호스트에서 `grok usage --json`으로 확인한다. 마스킹한 증거에 `status`, `period`, `usedPercent`, `resetsAt`, `payAsYouGo` 필드 유무를 적는다. 이 조회는 실패 턴과 모델 버킷의 연결을 증명하지 않는다.
