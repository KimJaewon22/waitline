"""T22 / F16·F08 — 대기 종료

[준비 및 사용자 입력]
T19 이후 “이 예약은 더 기다리지 마.”라고 요청한다. 확인된 예약 취소로 종료하는 경우도 별도로 시험한다.

[기대 결과·통과 기준]
해당 대기 작업과 예정 알림이 종료된다. 관련 없는 예약의 작업은 유지된다. 종료 이유가 기록된다.

(출처: docs/scenario.md. 구현 전이므로 skip.)
"""
import pytest


@pytest.mark.skip(reason="미구현: T22 대기 종료")
def test_T22_wait_end():
    raise NotImplementedError
