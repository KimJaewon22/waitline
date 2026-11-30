# 테스트 시나리오 T01~T28

원문: [scenario.md](scenario.md) 9~12장. 기능 연결표는 13장.

| ID | 기능 | 제목 | 테스트 파일 |
|---|---|---|---|
| T01 | F01·F12 | 개인 예약 등록 | tests/scenarios/test_T01_personal_reservation_register.py |
| T02 | F01·F12 | 단체방 PDF 등록 | tests/scenarios/test_T02_group_pdf_register.py |
| T03 | F02 | 불명확한 자료 처리 | tests/scenarios/test_T03_unclear_material.py |
| T04 | F01·F02·F07 | 중복·충돌 처리 | tests/scenarios/test_T04_duplicate_conflict.py |
| T05 | F09 | 자동 수신·분류 대기 | tests/scenarios/test_T05_auto_receive_pending.py |
| T06 | F09·F12 | 자동 수신 예약 배치 | tests/scenarios/test_T06_auto_receive_placement.py |
| T07 | F13·F14·F08 | 개인 예약 이동 | tests/scenarios/test_T07_move_personal_to_group.py |
| T08 | F14·F12 | 전체 현황 조회 | tests/scenarios/test_T08_all_reservations_view.py |
| T09 | F10·F12 | 다른 멤버의 공동 예약 조회 | tests/scenarios/test_T09_shared_view_by_members.py |
| T10 | F10 | 예약명 중복·미리보기 | tests/scenarios/test_T10_name_collision_preview.py |
| T11 | F03·F07 | 참석 상태 갱신 | tests/scenarios/test_T11_attendance_update.py |
| T12 | F04·F05·F07 | 결정 항목별 기한 분리 | tests/scenarios/test_T12_deadline_split_per_decision.py |
| T13 | F04·F05 | 필수 참석자·최소 인원 반영 | tests/scenarios/test_T13_required_person_min_headcount.py |
| T14 | F11 | 선택지 비용 비교 | tests/scenarios/test_T14_option_cost_compare.py |
| T15 | F05·F07 | 마감 경계·여유 시간 | tests/scenarios/test_T15_deadline_boundary_buffer.py |
| T16 | F02·F05 | 불확실한 조건 | tests/scenarios/test_T16_uncertain_conditions.py |
| T17 | F01·F07·F09 | 변경 확인서·갱신 이벤트 | tests/scenarios/test_T17_updated_confirmation_event.py |
| T18 | F15 | 관련 예약 전체 영향 | tests/scenarios/test_T18_related_reservations_impact.py |
| T19 | F16 | 대기 작업 등록 | tests/scenarios/test_T19_wait_task_register.py |
| T20 | F03·F07·F16 | 답변 도착으로 작업 종료 | tests/scenarios/test_T20_reply_ends_task.py |
| T21 | F08·F16 | 미응답·중복 실행·지연 실행 | tests/scenarios/test_T21_no_reply_duplicate_delayed.py |
| T22 | F16·F08 | 대기 종료 | tests/scenarios/test_T22_wait_end.py |
| T23 | F17 | 이동 시간 반영 | tests/scenarios/test_T23_travel_time.py |
| T24 | F17·F02 | 이동 정보 오류 | tests/scenarios/test_T24_travel_info_error.py |
| T25 | F06·F08 | 실제 처리 상태 구분 | tests/scenarios/test_T25_real_action_status.py |
| T26 | F12·F13·F14 | 접근 권한 검증 | tests/scenarios/test_T26_access_control.py |
| T27 | F07·F08·F13 | 저장 실패·상태 유지 | tests/scenarios/test_T27_save_failure_state.py |
| T28 | 전체 기능 | 반복 실행·실제 도구 사용 확인 | tests/scenarios/test_T28_repeatability_real_tools.py |
