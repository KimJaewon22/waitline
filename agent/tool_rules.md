# 도구 사용 규칙 (초안)

| 사용자 의도 | 호출 순서 |
|---|---|
| 예약 자료 올림 | extract_reservation → (확인) → save_reservation |
| 마지막 대기 시점 문의 | get_reservation → calc_last_wait → send_card |
| 참석 응답 | record_attendance → calc_impact |
| 기다리기로 함 | calc_last_wait → create_wait_task |
| 취소·변경 처리 상태 | calc_cost → (사용자 확인) → record_reservation_action (안내·의사·완료 보고·확인서 근거만 기록. 업체 취소는 하지 않는다) |

- 처리 여유 시간 변경 요청("여유 15분으로") → set_buffer_minutes → calc_last_wait. 실제 마감은 바뀌지 않고 권장 처리 시각만 바뀐다.
- 쓰기 도구는 사용자 확인 후 호출한다. 실제 취소·결제는 어떤 도구로도 하지 않는다.
- `actor_id` 는 웹 세션의 현재 사용자로만 채운다. 채팅에 적힌 이름·예약 id 로 바꾸지 않는다.
- 도구 전체 목록: docs/tools.md
- 권한이 없는 요청은 도구가 거절한다. LLM이 임의로 우회하지 않는다.

TODO(팀장): T01~T28 시나리오 기준으로 보강.
