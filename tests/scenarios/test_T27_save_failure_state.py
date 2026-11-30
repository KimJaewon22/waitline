"""T27 / F07·F08·F13 — 저장 실패·상태 유지

[준비 및 사용자 입력]
R01 이동 중 저장 도구 오류를 발생시킨다. 정상 이동 후 새로고침·재접속도 시험한다.

[기대 결과·통과 기준]
실패 시 원래 위치를 유지하고 성공 카드가 나오지 않는다. 정상 처리 후에는 재접속해도 위치·조건·이력이 유지된다. 재시도로 중복 예약이 생기지 않는다.

(출처: docs/scenario.md. 구현 전이므로 skip.)
"""
import pytest


@pytest.mark.skip(reason="미구현: T27 저장 실패·상태 유지")
def test_T27_save_failure_state():
    raise NotImplementedError
