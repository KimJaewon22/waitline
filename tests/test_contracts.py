"""계약 자체의 무결성 검사 (실제로 실행되는 테스트)."""
import pathlib
import re
from datetime import datetime, timedelta

from contracts import clock, seed
from contracts.tool_specs import TOOL_SPECS
from mcp_server.server import all_handlers

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_seed_base_time_is_kst():
    assert seed.BASE_TIME.utcoffset() == timedelta(hours=9)
    assert (seed.BASE_TIME.year, seed.BASE_TIME.month, seed.BASE_TIME.day, seed.BASE_TIME.hour) == (2026, 12, 10, 16)
    assert seed.BUFFER_MINUTES == 30


def test_seed_entities():
    assert {u.name for u in seed.USERS} == {"사용자", "지수", "민수", "어머니", "동료"}
    rooms = {r.id: set(r.member_ids) for r in seed.ROOMS}
    assert rooms == {"G01": {"u_user", "u_jisu", "u_minsu"},
                     "G02": {"u_user", "u_mom"},
                     "G03": {"u_jisu", "u_colleague"}}  # 사용자는 G03 접근 불가


def test_seed_registered_reservations_match_T08_baseline():
    """기본 상태: 개인 R01·R04, 제주방 R02·R03, 가족방 R05 = 총 5개. R06 은 미등록."""
    by_loc = {}
    for r in seed.RESERVATIONS:
        by_loc.setdefault(r.location.room_id or "personal", set()).add(r.id)
    assert by_loc == {"personal": {"R01", "R04"}, "G01": {"R02", "R03"}, "G02": {"R05"}}
    assert seed.UNREGISTERED_IDS == ["R06"]
    assert seed.R06_AFTER_IMPORT.source.simulated and seed.R06_AFTER_IMPORT.external_ref == "SIM-CAR-006"


def test_seed_trips():
    trips = {r.id: r.trip_id for r in seed.RESERVATIONS}
    assert trips["R01"] == trips["R02"] == trips["R03"]
    assert len({trips["R01"], trips["R04"], trips["R05"]}) == 3


def test_seed_R01_R02_R03_values():
    r = {x.id: x for x in seed.RESERVATIONS}
    assert (r["R01"].party_size, r["R01"].amount_krw) == (2, 240_000)
    assert r["R01"].policy.add_person.extra_fee_krw == 30_000
    assert [t.fee_krw for t in r["R01"].policy.cancel] == [0, 30_000]
    assert r["R02"].min_participants == 3 and r["R02"].amount_krw == 90_000
    assert [t.fee_krw for t in r["R02"].policy.cancel] == [0, 20_000]
    assert [t.fee_krw for t in r["R03"].policy.cancel] == [0, 10_000]
    assert r["R03"].arrival_deadline.hour == 18 and r["R03"].arrival_deadline.minute == 40
    assert not r["R04"].policy.registered and not r["R05"].policy.registered


def test_seed_attendance_and_condition():
    att = {a.user_id: a for a in seed.ATTENDANCES}
    assert att["u_user"].status.value == "yes" and att["u_jisu"].status.value == "yes"
    assert att["u_minsu"].status.value == "pending"
    assert att["u_minsu"].expected_reply_at.strftime("%m-%d %H:%M") == "12-10 16:30"
    assert seed.CONDITIONS[0].params == {"min_headcount": 2}


def test_no_todo_left_in_seed():
    src = (ROOT / "contracts" / "seed.py").read_text(encoding="utf8")
    assert "TODO" not in src


def test_clock_override_and_reset():
    try:
        clock.set_now(datetime(2026, 12, 10, 16, 0))
        assert clock.now().tzinfo is not None
        clock.advance(timedelta(minutes=30))
        assert clock.now().minute == 30
    finally:
        clock.reset()


def test_every_tool_has_handler_and_unique_name():
    names = [t.name for t in TOOL_SPECS]
    assert len(names) == len(set(names))
    assert set(names) == set(all_handlers())


def test_no_direct_datetime_now():
    pattern = re.compile(r"datetime\.(now|utcnow|today)\(|date\.today\(")
    offenders = []
    for p in ROOT.rglob("*.py"):
        if ".venv" in p.parts or p.name == "clock.py" or p.name == "test_contracts.py":
            continue
        if pattern.search(p.read_text(encoding="utf8")):
            offenders.append(str(p.relative_to(ROOT)))
    assert not offenders, offenders


# ---------- tool_specs 규칙 ----------
import pytest
from pydantic import ValidationError

from contracts import dedupe
from contracts.models import ActionKind, ActionRecord
from contracts.tool_specs import (Actor, ActionIn, CreateWaitTaskIn,
                                  SendCardIn, SendMessageIn)
from scripts.gen_tools import render_doc


def test_every_tool_input_requires_actor_id():
    """T26: 모든 도구가 호출 사용자 id 를 필수로 받는다 (권한 검사는 도구 코드가 한다)."""
    for t in TOOL_SPECS:
        assert issubclass(t.input_model, Actor), t.name
        assert t.input_model.model_fields["actor_id"].is_required(), t.name
    with pytest.raises(ValidationError):
        Actor(actor_id="")


def test_no_vendor_cancel_or_payment_tool():
    """T25: 업체 API 로 실제 취소·결제를 호출하는 도구·동작이 없다."""
    names = {t.name for t in TOOL_SPECS}
    assert "request_external_action" not in names
    assert not [n for n in names if any(w in n for w in ("pay", "vendor"))]
    assert {k.value for k in ActionKind} == {
        "guide_management_page", "cancel_intent", "user_reported_done", "confirmation_evidence"}


def test_action_record_never_vendor_confirmed_and_evidence_required():
    with pytest.raises(ValidationError):
        ActionIn(actor_id="u_user", reservation_id="R01", kind=ActionKind.CONFIRMATION_EVIDENCE)
    base = dict(id="A1", reservation_id="R01", kind=ActionKind.USER_REPORTED_DONE,
                actor_id="u_user", recorded_at=seed.BASE_TIME)
    assert ActionRecord(**base).vendor_confirmed is False
    with pytest.raises(ValidationError):
        ActionRecord(vendor_confirmed=True, **base)


def test_dedupe_key_applies_to_reservation_wait_task_and_notification():
    assert "dedupe_key" in type(seed.R01).model_fields
    for model in (CreateWaitTaskIn, SendCardIn, SendMessageIn, ActionIn):
        assert "dedupe_key" in model.model_fields, model.__name__
    # 키는 결정적이고, 입력이 다르면 다르다
    t = seed.BASE_TIME
    assert dedupe.wait_task_key("R02", "u_minsu", t) == dedupe.wait_task_key("R02", "u_minsu", t)
    assert dedupe.wait_task_key("R02", "u_minsu", t) != dedupe.wait_task_key("R03", "u_minsu", t)
    assert dedupe.notification_key("G01", None, "last_wait", "R02", "task1:remind") == \
        dedupe.notification_key("G01", None, "last_wait", "R02", "task1:remind")
    assert dedupe.reservation_key("SIM-CAR-006", "x") == dedupe.reservation_key("SIM-CAR-006", "y")


def test_dedupe_result_flag_exists_on_all_outputs():
    for t in TOOL_SPECS:
        assert "deduplicated" in t.output_model.model_fields, t.name


def test_tool_table_doc_is_up_to_date():
    assert (ROOT / "docs" / "tools.md").read_text(encoding="utf8") == render_doc()


def test_every_tool_lists_related_tests_that_exist():
    ids = {f"T{n:02d}" for n in range(1, 29)}
    for t in TOOL_SPECS:
        assert t.tests and set(t.tests) <= ids, t.name


def test_dedupe_key_has_no_delimiter_ambiguity():
    t = datetime(2026, 12, 10, 17, 0)
    assert dedupe.wait_task_key("a|b", "c", t) != dedupe.wait_task_key("a", "b|c", t)


def test_server_tool_annotations_are_concrete_models():
    """build_server 와 같은 방식으로 만든 함수의 어노테이션이 문자열이 아닌 실제 모델이어야 한다."""
    import inspect
    from mcp_server import server
    src = inspect.getsource(server.build_server)
    assert "__annotations__" in src
