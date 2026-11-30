"""T25: 페이지 안내, 취소 의사, 사용자 보고, 확인서 근거를 개별 기록한다."""
import pytest

from contracts import seed
from contracts.models import ActionKind
from contracts.tool_specs import ActionOut, ErrorCode, ReservationOut
from mcp_server.chat.service import DemoState, FIXTURES
from mcp_server.store import tools as store_tools


def test_T25_four_actions_and_matching_evidence():
    demo = DemoState()
    kinds = [ActionKind.GUIDE_MANAGEMENT_PAGE, ActionKind.CANCEL_INTENT,
             ActionKind.USER_REPORTED_DONE, ActionKind.CONFIRMATION_EVIDENCE]
    data = (FIXTURES / "R01/cancellation-confirmation.txt").read_bytes()
    for kind in kinds:
        evidence = data if kind == ActionKind.CONFIRMATION_EVIDENCE else None
        action = demo.record_action(seed.USER, None, "R01", kind, evidence_bytes=evidence)
        assert action["kind"] == kind.value
        assert action["vendor_confirmed"] is False
        assert bool(action["evidence"]) == bool(evidence)
    repeated = demo.record_action(seed.USER, None, "R01", kinds[-1], evidence_bytes=data)
    assert repeated["id"] == action["id"]
    assert repeated["evidence"]["simulated"] is True
    assert [a["kind"] for a in demo.state(seed.USER)["actions"]] == [k.value for k in kinds]
    assert demo.state(seed.USER, "G01")["actions"] == []


def test_T25_rejects_unrelated_evidence_and_other_user():
    demo = DemoState()
    for data in (b"R01: cancelled", (FIXTURES / "R01/confirmation.png").read_bytes()):
        with pytest.raises(ValueError):
            demo.record_action(seed.USER, None, "R01", ActionKind.CONFIRMATION_EVIDENCE, evidence_bytes=data)
    with pytest.raises(PermissionError):
        demo.record_action(seed.JISU, None, "R01", ActionKind.CANCEL_INTENT)
    with pytest.raises(PermissionError):
        demo.record_action(seed.USER, "G01", "R01", ActionKind.CANCEL_INTENT)
    assert not demo.state(seed.USER)["actions"]


def test_T25_store_failure_does_not_write_a_successful_local_action(monkeypatch):
    monkeypatch.setattr(store_tools, "record_reservation_action",
                        lambda args: ActionOut(ok=False, error_code=ErrorCode.TOOL_FAILURE))
    monkeypatch.setattr(store_tools, "get_reservation", lambda args: ReservationOut(reservation=seed.R01))
    demo = DemoState(store_mode="team")
    with pytest.raises(RuntimeError):
        demo.record_action(seed.USER, None, "R01", ActionKind.CANCEL_INTENT)
    assert not demo._actions
    assert demo._logs[-1][2].tool == "record_reservation_action" and not demo._logs[-1][2].ok
