"""T17 / F01·F07·F09 — 변경 확인서·갱신 이벤트

[준비 및 사용자 입력]
R01을 제주방으로 옮긴 상태에서 인원 추가 마감이 12/11 17:00으로 변경된 유효한 확인서를 올린다. 같은 변경을 모의 이벤트로도 검증한다.

[기대 결과·통과 기준]
권장 시각이 **12/11 16:30**으로 바뀐다. 현재 관리 위치인 제주방과 개인 전체 현황에 동일하게 반영된다. 중복 예약을 만들지 않고 출처·버전을
갱신한다.

(출처: docs/scenario.md. 실행 코드: tests/scenarios/extract_cases.py)
"""
from tests.scenarios.extract_cases import extract_env  # noqa: F401 (pytest fixture)
from tests.scenarios.extract_cases import case_T17 as test_T17_updated_confirmation_event  # noqa: F401
