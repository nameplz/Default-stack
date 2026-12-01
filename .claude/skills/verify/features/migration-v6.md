# v4·v5 DB에서의 이관 호환성

코디네이터가 이력 DB에 `init`을 실행하면 현재 스키마로 이관된다.

1. `"$helper" drive "$sandbox" migration-v6`를 실행한다. 검증 도구는 Git 이력의 `c94b299`와 `a0c2f88` CLI로 각각 Run, Task, 질문과 세션이 남은 Dispatch를 만든다. v5 Run에는 노트도 추가한다.
2. 현재 CLI의 `status`가 이전 DB에 이관을 안내하는지 확인한다. 같은 DB의 `init` 전후에 기존 행과 Claude 슬롯 기본값 2를 비교한다.
3. 새 노트를 추가하고 질문에 답해 같은 Dispatch의 턴 2를 연다. Cursor와 agy Task 생성, 반복 `init`, SQLite 무결성을 확인한다. 증거 디렉터리에 `migration-v4.json`과 `migration-v5.json`이 남는다.

[v7 이관 여정](migration-v7.md)에서 v6 DB의 백업과 복구를 검증한다.
