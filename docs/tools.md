# 도구 목록 (MCP)

`contracts/tool_specs.py` 에서 자동 생성한다. 직접 고치지 말고 `python scripts/gen_tools.py doc` 로 갱신한다.

공통 규칙
- 모든 입력에 `actor_id`(호출 사용자)가 필수이며, 권한 검사는 도구 안에서 코드로 한다 (T26).
- 업체 API 로 실제 취소·결제를 호출하는 도구는 없다 (T25).
- `dedupe_key`: 예약(`Reservation.dedupe_key`)·대기 작업·알림에 적용. 같은 키는 새로 만들지 않고 `deduplicated=true` 로 답한다.

| 도구 | 영역 | 입력 | 출력 | 담당 | 관련 T번호 |
|---|---|---|---|---|---|
| `extract_reservation` | 자료 분석 | ExtractIn: file_path?, text?, text_origin?, conversation_id? | ExtractOut: reservation_draft, missing_fields, draft_id, needs_confirmation | 팀원1 | T01, T02, T03, T04, T17 |
| `parse_event` | 자료 분석 | ParseEventIn: event_id, payload | ExtractOut: reservation_draft, missing_fields, draft_id, needs_confirmation | 팀원1 | T05, T06, T17 |
| `check_duplicate` | 예약 관리 | CheckDuplicateIn: reservation | CheckDuplicateOut: status, existing_reservation_id, conflicting_fields | 팀원2 | T04, T06, T17 |
| `save_reservation` | 예약 관리 | SaveReservationIn: reservation?, draft_id?, expected_version? | ReservationOut: reservation, message | 팀원2 | T01, T02, T04, T06, T17, T27 |
| `correct_reservation` | 예약 관리 | CorrectReservationIn: reservation_id, changes, source, expected_version? | ReservationOut: reservation, message | 팀원2 | T03, T04, T16 |
| `get_reservation` | 예약 관리 | ReservationIdIn: reservation_id | ReservationOut: reservation, message | 팀원2 | T01, T09, T10, T26 |
| `list_reservations` | 예약 관리 | ListReservationsIn: trip_id? | ListReservationsOut: reservations | 팀원2 | T08, T09, T10, T26 |
| `move_reservation` | 예약 관리 | MoveLocationIn: reservation_id, to_room_id?, trip_id? | ReservationOut: reservation, message | 팀원2 | T05, T06, T07, T26, T27 |
| `record_reservation_action` | 예약 관리 | ActionIn: reservation_id, kind, evidence?, note?, dedupe_key? | ActionOut: action, management_page_url | 팀원2 | T25 |
| `record_attendance` | 참석·조건 | RecordAttendanceIn: trip_id, user_id, status, expected_reply_at? | AttendanceOut: attendances | 팀원2 | T11, T12, T20 |
| `get_attendance` | 참석·조건 | TripIdIn: trip_id | AttendanceOut: attendances | 팀원2 | T11, T12, T13, T20 |
| `set_condition` | 참석·조건 | SetConditionIn: trip_id, kind, params? | ConditionOut: conditions | 팀원2 | T13 |
| `set_buffer_minutes` | 참석·조건 | SetBufferIn: buffer_minutes, trip_id? | BufferOut: buffer_minutes, trip_id | 팀원2 | T15 |
| `get_conditions` | 참석·조건 | TripIdIn: trip_id | ConditionOut: conditions | 팀원2 | T12, T13 |
| `calc_last_wait` | 결정 계산 | LastWaitIn: reservation_id | LastWaitOut: decisions, last_wait_at, deadline_at, applied_tier, buffer_minutes, reasoning | 팀장 | T12, T13, T15, T16, T17 |
| `calc_cost` | 결정 계산 | CostIn: reservation_id, at?, operation? | CostOut: fee_krw, refund_krw, per_person_krw | 팀장 | T14, T15 |
| `compare_options` | 결정 계산 | CompareOptionsIn: reservation_id, options | CompareOptionsOut: results | 팀장 | T14 |
| `calc_impact` | 결정 계산 | ReservationIdIn: reservation_id | ImpactOut: conditions_met, headcount_yes, headcount_pending, affected_reservation_ids, ordered_decisions, recommendation | 팀장 | T11, T12, T13, T18 |
| `recommend_decision_time` | 결정 계산 | DecisionTimeIn: reservation_id, late_prob?, decline_prob?, late_delay_minutes?, unnecessary_cancel_loss_krw? | DecisionTimeOut: recommended_at, expected_cost_krw, candidates, assumptions, missing_info, reasoning | 팀장 | T12, T15 |
| `calc_travel_feasibility` | 결정 계산 | TravelFeasibilityIn: reservation_id, origin, arrival_at | TravelFeasibilityOut: expected_arrival, arrival_deadline, margin_minutes, feasible, missing_info, travel_source | 팀장 | T23, T24 |
| `create_wait_task` | 대기 작업 | CreateWaitTaskIn: reservation_id, target_user_id?, check_at, last_wait_at?, dedupe_key? | WaitTaskOut: tasks | 팀원2 | T19, T20, T21 |
| `list_wait_tasks` | 대기 작업 | ListWaitTasksIn: reservation_id? | WaitTaskOut: tasks | 팀원2 | T19, T22 |
| `run_due_wait_tasks` | 대기 작업 | RunDueIn: (공통만) | WaitTaskOut: tasks | 팀원2 | T19, T20, T21 |
| `end_wait_task` | 대기 작업 | EndWaitTaskIn: task_id, reason | WaitTaskOut: tasks | 팀원2 | T20, T22 |
| `retry_wait_task` | 대기 작업 | WaitTaskIdIn: task_id | WaitTaskOut: tasks | 팀원2 | T21, T27 |
| `inject_mock_event` | 외부 정보 연결 | MockEventIn: event_id | ReservationOut: reservation, message | 팀원3 | T05, T06, T17 |
| `lookup_travel_time` | 외부 정보 연결 | TravelTimeIn: origin, destination_reservation_id | TravelTimeOut: travel_minutes, extra_buffer_minutes, source, real_api | 팀원3 | T23, T24 |
| `send_card` | 채팅 응답 | SendCardIn: user_id?, card_type, reservation_id?, data?, dedupe_key? | ChatOut: delivered, notification | 팀원3 | T05, T07, T12, T13, T14, T21 |
| `send_message` | 채팅 응답 | SendMessageIn: user_id?, text, reservation_id?, dedupe_key? | ChatOut: delivered, notification | 팀원3 | T05, T19, T21 |
| `get_context` | 채팅 응답 | Actor: (공통만) | ContextOut: now, is_test_clock, actor, room, rooms, trips | 팀원3 | T26 |
| `list_room_members` | 채팅 응답 | ListRoomMembersIn: name_query? | MembersOut: members | 팀원3 | T26 |
| `search_reservations` | 예약 관리 | SearchReservationsIn: query | ListReservationsOut: reservations | 팀원2 | T10, T26 |
| `complete_draft` | 예약 관리 | CompleteDraftIn: draft_id, answers, evidence, confirm_fields?, conversation_id? | DraftOut: draft_id, reservation_draft, missing_fields, needs_confirmation, ready_to_save | 팀원2 | T03 |
| `list_drafts` | 예약 관리 | ListDraftsIn: conversation_id? | DraftListOut: drafts | 팀원2 | T03 |
| `discard_draft` | 예약 관리 | DiscardDraftIn: draft_id, reason? | DraftOut: draft_id, reservation_draft, missing_fields, needs_confirmation, ready_to_save | 팀원2 | T03 |
| `test_set_clock` | 외부 정보 연결 | TestSetClockIn: at? | TestControlOut: now, actor_id, message, tasks | 팀원3 | T19, T20 |
| `test_reset` | 외부 정보 연결 | TestResetIn: scenario | TestControlOut: now, actor_id, message, tasks | 팀원3 | T19 |
| `test_run_due_tasks` | 외부 정보 연결 | Actor: (공통만) | TestControlOut: now, actor_id, message, tasks | 팀원3 | T19, T21 |
| `test_inject_event` | 외부 정보 연결 | MockEventIn: event_id | ReservationOut: reservation, message | 팀원3 | T05, T06, T17 |

입력 필드 뒤 `?` 는 선택값. 모든 입력에는 공통으로 `actor_id`, `room_id?` 가 있다.
