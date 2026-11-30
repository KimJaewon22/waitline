"""T16 / F02·F05 — 불확실한 조건

[준비 및 사용자 입력]
인원 추가 조건을 ‘잔여 수량이 있을 때 가능’으로 바꾼다. 또는 날짜가 ‘내일까지’인데 기준일을 제공하지 않는다.

[기대 결과·통과 기준]
잔여 수량·기준일을 확인해야 한다고 표시한다. 인원 추가 보장이나 확정 마감을 만들어내지 않는다.

(출처: docs/scenario.md. 구현 전이므로 skip.)
"""
from datetime import date

from mcp_server.calc.deadlines import (DecisionKind, DecisionStatus,
                                       resolve_relative_deadline)
from mcp_server.calc.tools import report_for
from tests.calc_support import ds  # noqa: F401


def test_T16_add_person_requires_availability(ds):
    ds.get_reservation("R01").policy.add_person.requires_availability = True
    add = report_for(ds.get_reservation("R01"), ds).get(DecisionKind.ADD_PERSON)
    assert add.status == DecisionStatus.MISSING_INFO
    assert add.missing_info == ["잔여 수량"]
    # 보장·확정 마감을 만들지 않는다
    assert add.deadline_at is None and add.last_wait_at is None


def test_T16_relative_deadline_needs_reference_date():
    r = resolve_relative_deadline("내일까지", None)
    assert r.resolved_date is None and r.missing_info == ["기준일"]
    ok = resolve_relative_deadline("내일까지", date(2026, 12, 10))
    assert ok.resolved_date == date(2026, 12, 11) and ok.missing_info == []


def test_T16_unregistered_policy_is_missing_info(ds):
    cancel = report_for(ds.get_reservation("R04"), ds).get(DecisionKind.CANCEL)
    assert cancel.status == DecisionStatus.MISSING_INFO
    assert cancel.deadline_at is None and cancel.last_wait_at is None
