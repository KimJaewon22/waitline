"""무료 취소 기한이 빠진 확인서를 '누락 없음'으로 통과시키지 않는지 (12/9 정우진 보고).

가림 표시([가려짐]/[읽을 수 없음])가 아닌 다른 모양으로 날짜가 빠져도 policy.cancel 을 확인 필요로 남겨야 한다.
"""
from pathlib import Path

import pytest

from contracts.tool_specs import ExtractIn
from mcp_server.extract.tools import extract_reservation

SAMPLES = Path(__file__).parent / "extract_samples"
MASKED = (SAMPLES / "png_missing-free-cancellation-date.txt").read_text(encoding="utf-8")
FREE_LINE = "무료 취소 [가려짐] 18:00 전까지"

VARIANTS = {
    "가림 표시 그대로": MASKED,
    "날짜만 빠짐": MASKED.replace("[가려짐] ", ""),
    "빈칸 밑줄": MASKED.replace("[가려짐]", "____"),
    "값 없이 제목만": MASKED.replace(FREE_LINE, "무료 취소"),
    "무료 취소 줄 자체가 없음": MASKED.replace(FREE_LINE + "\n", ""),
}


@pytest.mark.parametrize("origin", ["model_transcription", "user_text"])
@pytest.mark.parametrize("name", list(VARIANTS))
def test_free_cancel_without_date_is_missing(name, origin):
    out = extract_reservation(ExtractIn(actor_id="u_user", text=VARIANTS[name], text_origin=origin))
    assert "policy.cancel" in out.missing_fields, name


@pytest.mark.parametrize("origin", ["model_transcription", "user_text"])
def test_complete_confirmation_still_has_no_missing(origin):
    text = (SAMPLES / "png_confirmation.txt").read_text(encoding="utf-8")
    out = extract_reservation(ExtractIn(actor_id="u_user", text=text, text_origin=origin))
    assert out.missing_fields == []
