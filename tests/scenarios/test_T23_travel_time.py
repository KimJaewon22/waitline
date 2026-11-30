"""T23 / F17 — 이동 시간 반영

[준비 및 사용자 입력]
R03에 대해 공항 도착 시각 17:00과 18:00을 각각 적용한다.

[기대 결과·통과 기준]
17:00 도착 시 식당 예상 도착 **17:50**, 18:00 도착 시 **18:50**이다. 후자는 허용 시각 18:40을 10분 넘는다고 알리고 식당
시간 변경·조건 확인을 제안한다. 40분의 출처를 테스트 응답으로 표시한다.

(출처: docs/scenario.md. 구현 전이므로 skip.)
"""
import pytest


@pytest.mark.skip(reason="미구현: T23 이동 시간 반영")
def test_T23_travel_time():
    raise NotImplementedError
