# 도구 사용 규칙 (초안)

| 사용자 의도 | 호출 순서 |
|---|---|
| 예약 자료 올림 | extract_reservation → (확인) → save_reservation |
| 마지막 대기 시점 문의 | get_reservation → calc_last_wait → send_card |
| 참석 응답 | record_attendance → calc_impact |
| 기다리기로 함 | calc_last_wait → create_wait_task |
| 취소·변경 처리 상태 | calc_cost → (사용자 확인) → record_reservation_action (안내·의사·완료 보고·확인서 근거만 기록. 업체 취소는 하지 않는다) |

<<<<<<< HEAD
- 처리 여유 시간 변경 요청("여유 15분으로") → set_buffer_minutes → calc_last_wait. 실제 마감은 바뀌지 않고 권장 처리 시각만 바뀐다.
- "언제 결정하는 게 제일 싸?"·"기다려도 돼?"(수수료 구간 + 답변 지연) → recommend_decision_time (읽기 전용 추천). 답변 지연·불참 확률은 가정값(기본 30%/30%/24시간)이므로 결과의 assumptions 를 함께 말하고, 사용자가 값을 주면 그 값으로 다시 부른다. 마감 계산(calc_last_wait)을 대체하지 않는다.
=======
- 처리 여유 시간 변경 요청("여유 15분으로") → set_buffer_minutes(특정 여행만이면 trip_id 지정, 없으면 전역 기본값) → calc_last_wait. 여행별 값이 없는 여행은 전역 기본값을 따른다. 실제 마감은 바뀌지 않고 권장 처리 시각만 바뀐다.
>>>>>>> d570ebc (운영 기반: CI, 여행별 처리 여유 시간, 실행 내역 계산 근거 카드)
- 쓰기 도구는 사용자 확인 후 호출한다. 실제 취소·결제는 어떤 도구로도 하지 않는다.
- `actor_id` 는 웹 세션의 현재 사용자로만 채운다. 채팅에 적힌 이름·예약 id 로 바꾸지 않는다.
- 도구 전체 목록: docs/tools.md
- 권한이 없는 요청은 도구가 거절한다. LLM이 임의로 우회하지 않는다.

TODO(팀장): T01~T28 시나리오 기준으로 보강.
