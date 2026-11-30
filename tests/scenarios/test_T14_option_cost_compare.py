"""T14 / F11 — 선택지 비용 비교

[준비 및 사용자 입력]
R01에 대해 “지금 취소, 내일 11시에 취소, 2명 진행, 3명 진행을 비교해줘.”

[기대 결과·통과 기준]
지금 취소 수수료 **0원**, 내일 취소 **30,000원**, 2명 진행 총 **240,000원·1인 120,000원**, 3명 진행 예상 총
**270,000원·1인 90,000원**이다. 비교로 실제 예약·결제·참석 상태가 바뀌지 않는다.

(출처: docs/scenario.md. 구현 전이므로 skip.)
"""
import pytest


@pytest.mark.skip(reason="미구현: T14 선택지 비용 비교")
def test_T14_option_cost_compare():
    raise NotImplementedError
