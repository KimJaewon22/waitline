"""T26 / F12·F13·F14 — 접근 권한 검증

[준비 및 사용자 입력]
지수가 사용자의 개인 예약 R04를 조회·이동하려 한다. 제주방에서 가족방의 R05를 조회한다. 사용자이 회사방으로 이동을 요청한다.

[기대 결과·통과 기준]
권한 없는 조회·이동을 차단한다. 예약 상세·원본·근거가 유출되지 않는다. 채팅에 다른 사람의 이름이나 예약 ID를 적는 것만으로 권한이 바뀌지 않는다.

(출처: docs/scenario.md. 구현 전이므로 skip.)
"""
import pytest


@pytest.mark.skip(reason="미구현: T26 접근 권한 검증")
def test_T26_access_control():
    raise NotImplementedError
