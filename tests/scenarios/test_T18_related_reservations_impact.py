"""T18 / F15 — 관련 예약 전체 영향

[준비 및 사용자 입력]
R01을 제주방으로 옮긴 상태에서 “민수 답이 내일 오전 11시로 늦어졌어.”

[기대 결과·통과 기준]
같은 제주 여행의 R01·R02·R03을 확인한다. R01은 유지 가능, R02는 답변 시각 조정 필요로 구분한다. 관계없는 부산·강릉 예약은 변경하지
않는다. 같은 방의 다른 여행 예약도 잘못 묶지 않는다.

(출처: docs/scenario.md. 구현 전이므로 skip.)
"""
import pytest


@pytest.mark.skip(reason="미구현: T18 관련 예약 전체 영향")
def test_T18_related_reservations_impact():
    raise NotImplementedError
