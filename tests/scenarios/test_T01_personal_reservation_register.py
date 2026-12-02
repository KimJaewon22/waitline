"""T01 / F01·F12 — 개인 예약 등록

[준비 및 사용자 입력]
R01 미등록. 사용자 개인 채팅에 숙소 이미지를 올리고 “제주 숙소로 저장해줘.”

[기대 결과·통과 기준]
R01이 개인 예약으로 생성된다. 날짜·2명·240,000원·마감·추가 요금이 정확하다. 근거를 확인할 수 있고 다른 사용자에게 보이지 않는다. 동일 내용을
텍스트로 입력한 경우도 별도 초기화 후 검증한다.

(출처: docs/scenario.md. 실행 코드: tests/scenarios/extract_cases.py)
"""
from tests.scenarios.extract_cases import extract_env  # noqa: F401 (pytest fixture)
from tests.scenarios.extract_cases import case_T01 as test_T01_personal_reservation_register  # noqa: F401
