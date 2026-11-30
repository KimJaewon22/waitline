"""T20 / F03·F07·F16 — 답변 도착으로 작업 종료

[준비 및 사용자 입력]
T19 이후 16:50에 민수가 참석 확정 응답을 보낸다. 이후 시각을 17:00으로 진행한다.

[기대 결과·통과 기준]
참석 상태와 체험 진행 조건이 갱신된다. 대기 작업이 종료되고 17시에 ‘아직 미응답’ 알림이 발송되지 않는다.

(출처: docs/scenario.md. 구현 전이므로 skip.)
"""
import pytest


@pytest.mark.skip(reason="미구현: T20 답변 도착으로 작업 종료")
def test_T20_reply_ends_task():
    raise NotImplementedError
