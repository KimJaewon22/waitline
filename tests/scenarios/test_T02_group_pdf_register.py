"""T02 / F01·F12 — 단체방 PDF 등록

[준비 및 사용자 입력]
R02 미등록. 지수가 제주 여행방에 체험 PDF를 올린다.

[기대 결과·통과 기준]
해당 방의 공동 예약으로 저장된다. 최소 3명 조건과 취소 규정이 추출되고 방 멤버가 조회할 수 있다.

(출처: docs/scenario.md. 실행 코드: tests/scenarios/extract_cases.py)
"""
from tests.scenarios.extract_cases import extract_env  # noqa: F401 (pytest fixture)
from tests.scenarios.extract_cases import case_T02 as test_T02_group_pdf_register  # noqa: F401
