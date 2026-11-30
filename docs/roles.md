# 업무 분담표

팀은 팀장 1명 + 팀원 3명(팀원1·2·3)이다.

| 영역 | 폴더 | 담당 | 브랜치 |
|---|---|---|---|
| 계산 엔진(기한·비용·영향) | mcp_server/calc/ | 팀장 | feat/calc |
| 공통 계약·에이전트·docs·seed | contracts/, agent/, docs/, testdata/ | 팀장 | feat/contracts |
| 자료 분석 | mcp_server/extract/ | 팀원1 | feat/extract |
| 예약·권한·참석·대기 작업, DB, 스케줄러 | mcp_server/store/ | 팀원2 | feat/store |
| 카드·알림 전달, 웹 채팅 시연 | mcp_server/chat/, web/ | 팀원3 | feat/chat |

`contracts/` 는 팀장만 수정한다 (CODEOWNERS). 변경이 필요하면 팀장에게 요청.
