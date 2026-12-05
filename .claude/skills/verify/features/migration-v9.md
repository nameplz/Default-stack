# v8 DB를 v9로 이관

1. `"$helper" drive "$sandbox" migration-v9`을 실행한다. v8(`9f1f2fc`) CLI로 자동 재개에 동의한 Run을 만들고 기존 스키마에 정상 미완료 예약을 준비한다.
2. 현재 CLI의 `status`가 이관 전 DB를 거부하고, 오류에 ``v3~v8 DB는 기존 절대 경로에 `init`을 한 번 실행해 v9로 이관한다.``가 있는지 확인한다. 한 번의 `init`으로 v9가 되는지 확인한다. 이관 전후 `status`에서 기존 Task에 `model: null`, `effort: null`이 채워지고 `due_resumes`가 유지되는지 대조한다.
3. 이관된 DB에서 `--model`과 `--effort`를 지정한 새 Task 생성, 반복 `init` 결과, 외래 키, SQLite 무결성, v8 CLI의 업그레이드된 경로 거부를 확인한다. `migration-v8-to-v9.json`과 `verdict.json`을 증거로 남긴다.

[v7 DB의 직접 이관](migration-v8.md)도 실행한다.
