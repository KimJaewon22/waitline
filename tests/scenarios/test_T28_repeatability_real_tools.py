"""T28 / 전체 기능 — 반복 실행·실제 도구 사용 확인

[준비 및 사용자 입력]
동일 초기 데이터·기준 시각으로 T12·T14·T18·T23을 반복한다. 도구 실행 내역과 저장 상태를 확인한다.

[기대 결과·통과 기준]
날짜·금액·판단 상태가 동일하다. 사용자 입력을 바꾸면 관련 결과가 바뀐다. 필요한 조회·계산·저장 도구가 실제 호출된다. 문구만 바뀌는 정적 화면으로
처리하지 않는다.

(출처: docs/scenario.md. 구현 전이므로 skip.)
"""
import pytest


@pytest.mark.skip(reason="미구현: T28 반복 실행·실제 도구 사용 확인")
def test_T28_repeatability_real_tools():
    raise NotImplementedError
