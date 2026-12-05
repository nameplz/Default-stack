# v7 DB를 현재 스키마로 이관

1. `"$helper" drive "$sandbox" migration-v8`을 실행한다. 단계 2(`b7e21cd`) CLI로 자동 재개에 동의한 Run을 만들고 기존 스키마에 정상 미완료 예약을 준비한다.
2. 현재 CLI의 `status`가 이관 전 DB를 거부하고, 오류에 ``v3~v8 DB는 기존 절대 경로에 `init`을 한 번 실행해 v9로 이관한다.``가 있는지 확인한다. 한 번의 `init`으로 v9가 되는지 확인한다. 이관 전후 `status`와 `due_resumes`를 대조하고 기존 Task에 `model: null`, `effort: null`이 채워지는지 확인한다.
3. 반복 `init` 결과, 외래 키, SQLite 무결성, 이전 CLI의 업그레이드된 경로 거부를 확인한다. `migration-v7-to-v9.json`과 `verdict.json`을 증거로 남긴다.

[v8 DB를 v9로 이관](migration-v9.md)과 [v6 DB의 직접 이관](migration-v7.md)도 실행한다.
