"""T03 / F02 — 불명확한 자료 처리

[준비 및 사용자 입력]
R01 이미지에서 무료 취소 날짜를 가린다. 이후 사용자가 정확한 날짜를 답한다.

[기대 결과·통과 기준]
날짜를 추측하지 않고 필요한 내용만 질문한다. 답변 후 계산하며, 보완 정보의 출처를 사용자 입력으로 기록한다. 읽을 수 없는 파일도 성공으로 표시하지
않는다.

(출처: docs/scenario.md. 실행 코드: tests/scenarios/extract_cases.py)
"""
from tests.scenarios.extract_cases import extract_env  # noqa: F401 (pytest fixture)
from tests.scenarios.extract_cases import case_T03 as test_T03_unclear_material, case_T03_unreadable_file_is_not_success as test_T03_unreadable_file_is_not_success  # noqa: F401
