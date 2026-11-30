"""T25 / F06·F08 — 실제 처리 상태 구분

[준비 및 사용자 입력]
예약 관리 페이지 열기 → “취소할 생각이야” → “취소했어” → 취소 확인서 제공 순서로 시험한다.

[기대 결과·통과 기준]
페이지 열기·의사 표현만으로 완료되지 않는다. “취소했어”는 사용자 보고로 기록한다. 확인서 확인 시 그 근거를 별도로 기록한다. 실제 업체 API 호출 없이
‘업체 취소 성공’이라고 표시하지 않는다.

(출처: docs/scenario.md. 구현 전이므로 skip.)
"""
import pytest


@pytest.mark.skip(reason="미구현: T25 실제 처리 상태 구분")
def test_T25_real_action_status():
    raise NotImplementedError
