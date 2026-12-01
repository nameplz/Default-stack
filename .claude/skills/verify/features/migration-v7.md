# v6 DB를 현재 스키마로 이관

1. `"$helper" drive "$sandbox" migration-v7`를 실행한다. 도구는 `1d7ac51`의 CLI로 Run, 재시도 연결, 질문·이벤트, 진행 정보, 노트, hold PR이 들어 있는 v6 DB를 준비한다.
2. 기존 DB에 현재 CLI의 `init`을 실행한다. 기존 행과 Claude 슬롯 설정을 보존하고 `auto_continue`가 0인지 확인한다. 자기 참조·질문·PR 연결과 기존 Dispatch 인덱스, SQLite 무결성, 반복 `init`을 검사한다.
3. 실행 중인 v6 DB와 외래 키가 잘못된 사본은 이관을 거부해야 한다. 두 사본의 스키마와 행을 전후 비교한다. 이전 CLI가 이관된 DB의 경로를 거부하고, 백업 사본에서는 기존 Run을 여는지 확인한다.
4. 이관된 질문에 답하고 같은 세션으로 턴 2를 연다. Cursor와 agy Task를 생성한다. `migration-v6.json`과 `verdict.json`을 증거 경로에 남긴다.
