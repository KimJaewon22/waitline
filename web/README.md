# web — 웹 채팅 시연 화면

가볍게 구현한다 (FastAPI + 정적 HTML 가정). TODO(팀원3)

## 화면
- 채팅창 (사용자 입력 → 에이전트 응답, 카드 렌더링)

## 테스트 도구 (시연 전용 패널, 운영에서는 비활성)
| 기능 | 엔드포인트(안) | 동작 |
|---|---|---|
| 사용자 전환 | POST /test/switch-user | 사용자/지수/민수 중 선택 |
| 시각 변경 | POST /test/set-clock | contracts.clock.set_now, 이후 scheduler.tick() |
| 이벤트 주입 | POST /test/inject-event | testdata 이벤트를 parse_event 로 전달 |
| 초기화 | POST /test/reset | store.db.reset_to_seed() + clock 기준 시각(2026-12-10 16:00 KST) 복원 |
