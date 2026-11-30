"""T12 / F04·F05·F07 — 결정 항목별 기한 분리

[준비 및 사용자 입력]
민수의 답변 예정 시각을 12/11 11:00으로 바꾼다.

[기대 결과·통과 기준]
숙소는 2명만으로 유지 가능하다. 숙소 인원 추가 권장 시각은 **12/11 14:30**이다. 체험은 최소 인원이 부족하고 취소 권장 시각이 **12/10
17:30**이므로 답변 시각 조정 필요로 표시한다.

(출처: docs/scenario.md. 구현 전이므로 skip.)
"""
import pytest


@pytest.mark.skip(reason="미구현: T12 결정 항목별 기한 분리")
def test_T12_deadline_split_per_decision():
    raise NotImplementedError
