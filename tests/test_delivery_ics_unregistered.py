from contracts import seed
from contracts.models import Policy
from mcp_server.delivery import ics
from tests.test_delivery_ics import unfold


def test_ics_unregistered_policy_exports_no_decision_deadline():
    r = seed.R02.model_copy(update={"policy": Policy(registered=False, cancel=seed.R02.policy.cancel)})
    lines = unfold(ics.build_calendar([r]))
    assert not any("결정 기한" in l for l in lines)
    assert lines.count("BEGIN:VEVENT") == 1  # 이용일 일정만
