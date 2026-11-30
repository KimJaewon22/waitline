"""T19 / F16 — 대기 작업 등록

[준비 및 사용자 입력]
“체험은 오늘 17시까지 민수 답을 기다려줘.”

[기대 결과·통과 기준]
R02·민수·확인 시각 17:00·제주방을 연결한 대기 작업이 저장된다. 동일 요청의 재전달로 중복 작업이 생기지 않는다. 추가로 1분 뒤 확인하는 작업을
만들어 실제 시계에서도 스케줄러 실행을 검증한다.

(출처: docs/scenario.md. 구현 전이므로 skip.)
"""
import pytest


@pytest.mark.skip(reason="미구현: T19 대기 작업 등록")
def test_T19_wait_task_register():
    raise NotImplementedError
