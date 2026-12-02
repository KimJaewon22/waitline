"""T04 / F01·F02·F07 — 중복·충돌 처리

[준비 및 사용자 입력]
같은 예약 확인서를 두 번 올린다. 이어서 같은 예약 번호지만 금액이 다른 자료를 올린다.

[기대 결과·통과 기준]
동일 자료는 예약을 중복 생성하지 않는다. 금액 충돌에 근거가 부족하면 임의로 덮어쓰지 않고 확인을 요청한다.

(출처: docs/scenario.md. 실행 코드: tests/scenarios/extract_cases.py)
"""
from tests.scenarios.extract_cases import extract_env  # noqa: F401 (pytest fixture)
from tests.scenarios.extract_cases import case_T04 as test_T04_duplicate_conflict  # noqa: F401
