"""실행 내역의 계산 근거(basis): 하위호환과 화면 전달."""
from contracts import clock, seed
from contracts.execution_log import BasisStep, ExecutionRecord
from mcp_server.chat.service import demo


def test_basis_is_optional_for_old_records():
    old = ExecutionRecord.model_validate({"tool": "x", "input_summary": "s", "ok": True})
    assert old.basis == []
    assert ExecutionRecord.model_validate_json(old.model_dump_json()).basis == []


def test_basis_reaches_web_state_logs():
    demo.reset()
    try:
        record = ExecutionRecord(tool="calc_last_wait", input_summary="reservation_id=R02", ok=True, basis=[
            BasisStep(title="취소", inputs=["실제 마감 12/10 18:00", "처리 여유 15분"],
                      rule="권장 처리 시각 = 실제 마감 - 처리 여유", result="12/10 17:45")])
        demo.log_result(seed.USER, None, record)
        logs = demo.state(seed.USER)["logs"]
        assert logs[-1]["basis"][0]["inputs"] == ["실제 마감 12/10 18:00", "처리 여유 15분"]
        assert logs[-1]["basis"][0]["result"] == "12/10 17:45"
    finally:
        demo.reset()
        clock.reset()
