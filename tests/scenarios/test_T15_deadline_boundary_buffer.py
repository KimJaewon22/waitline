"""T15 / F05·F07 — 마감 경계·여유 시간

[준비 및 사용자 입력]
R02 기준 시각을 17:29:59 → 17:30 → 18:00으로 변경한다. 여유 시간을 15분으로 바꾸는 경우도 초기화 후 시험한다.

[기대 결과·통과 기준]
17:30부터 권장 처리 시각 도달을 표시한다. 18:00에는 무료 취소가 종료되고 수수료 **20,000원**을 적용한다. 여유 시간 15분일 때 권장
시각은 **17:45**, 실제 마감은 계속 18:00이다.

(출처: docs/scenario.md. 구현 전이므로 skip.)
"""
import pytest


@pytest.mark.skip(reason="미구현: T15 마감 경계·여유 시간")
def test_T15_deadline_boundary_buffer():
    raise NotImplementedError
