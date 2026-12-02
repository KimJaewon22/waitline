"""extract 도구 단위 테스트 (담당: 김건). 시나리오 T01~T04·T17 중 '자료 분석' 부분을 검증한다.

저장·중복 판정(store)과 기한 계산(calc)은 각 담당 테스트에서 검증한다.
샘플 확인서: tests/extract_samples/ (정식 테스트 데이터 R01~R06 이 올라오면 그 파일로도 검증)
"""
from __future__ import annotations

from datetime import date, datetime, time
from pathlib import Path

import pytest

from contracts import seed
from contracts.clock import KST
from contracts.models import LocationKind, SourceKind
from contracts.tool_specs import ErrorCode, ExtractIn, ParseEventIn
from mcp_server.extract import reader
from mcp_server.extract.tools import UNNAMED, extract_reservation, parse_event

SAMPLES = Path(__file__).parent / "extract_samples"


@pytest.fixture(autouse=True)
def _allow_test_dirs(monkeypatch):
    """운영 기본은 uploads/ 만 허용이므로, 이 파일이 읽는 샘플·동봉 자료 폴더만 추가로 연다 (tests/ 전체는 열지 않는다)."""
    import os
    monkeypatch.setenv("EXTRACT_ALLOWED_DIRS", os.pathsep.join([str(SAMPLES), str(Path(__file__).resolve().parents[1] / "testdata")]))


def run(name: str, room_id=None, actor="u_user"):
    return extract_reservation(ExtractIn(actor_id=actor, room_id=room_id, file_path=str(SAMPLES / name)))


def test_unreadable_add_person_rule_is_unconfirmed_not_impossible():
    """인원 추가 요금을 읽지 못하면 add_person=None 이지만 '불가'가 아니라 '미확인'(add_person_registered=False)."""
    d = run("r01_add_fee_unreadable.txt").reservation_draft
    assert d.policy.add_person is None and d.policy.add_person_registered is False
    assert d.policy.registered is True  # 취소 규정은 읽었다
    ok = run("r01_stay.txt").reservation_draft
    assert ok.policy.add_person_registered is True and ok.policy.add_person is not None


def tiers(draft):
    return [(t.deadline, t.fee_krw) for t in draft.policy.cancel]


def dt(month, day, hour, minute=0):
    return datetime(2026, month, day, hour, minute, tzinfo=KST)


# ---------- T01: 개인 예약 등록 (텍스트 입력) ----------
def test_T01_text_matches_seed_R01():
    out = run("r01_stay.txt")
    d = out.reservation_draft

    assert out.ok and out.missing_fields == []
    assert (d.use_date, d.use_end_date) == (seed.R01.use_date, seed.R01.use_end_date)
    assert (d.party_size, d.amount_krw) == (seed.R01.party_size, seed.R01.amount_krw)
    assert tiers(d) == tiers(seed.R01)
    assert d.policy.registered is True
    assert d.policy.add_person == seed.R01.policy.add_person
    assert d.location.kind == LocationKind.PERSONAL and d.owner_id == "u_user"


def test_T01_evidence_links_each_value_to_source_line():
    d = run("r01_stay.txt").reservation_draft
    assert d.source.kind == SourceKind.MANUAL
    assert "[amount_krw] 결제 금액: 240,000원" in d.source.evidence
    assert "[policy.add_person]" in d.source.evidence


# ---------- T02: 단체방 PDF 등록 ----------
def test_T02_pdf_in_group_room_matches_seed_R02():
    out = run("r02_experience.pdf", room_id="G01", actor="u_jisu")
    d = out.reservation_draft

    assert out.ok and out.missing_fields == []
    assert d.location.kind == LocationKind.ROOM and d.location.room_id == "G01"
    assert (d.use_date, d.use_time) == (seed.R02.use_date, seed.R02.use_time)
    assert (d.party_size, d.amount_krw, d.min_participants) == (3, 90_000, 3)
    assert tiers(d) == tiers(seed.R02)  # 글자와 표로 두 번 나온 구간도 한 번만
    assert d.source.kind == SourceKind.PDF


# ---------- T03: 불명확한 자료 ----------
def test_T03_masked_free_cancel_date_is_not_guessed():
    out = run("r01_masked.txt")
    d = out.reservation_draft

    assert out.ok
    assert "policy.cancel" in out.missing_fields
    assert d.policy.registered is False  # 계산 엔진이 '무료 취소 없음'으로 오해하지 않게
    assert tiers(d) == [(dt(12, 11, 18), 30_000)]  # 읽은 구간은 남겨 둔다
    assert dt(12, 10, 18) not in [t for t, _ in tiers(d)]
    assert "가려지거나 읽을 수 없음" in d.source.evidence


def test_T03_unreadable_file_is_not_success():
    out = run("not_reservation.txt")
    assert out.ok is False and out.error_code == ErrorCode.INVALID_INPUT
    assert out.reservation_draft is None
    assert out.record and out.record.ok is False


def test_missing_use_date_returns_no_draft():
    out = run("no_use_date.txt")
    assert out.ok is False and out.error_code == ErrorCode.MISSING_INFO
    assert "use_date" in out.missing_fields


def test_relative_date_is_not_calculated():
    out = run("r01_relative.txt")
    assert "policy.cancel" in out.missing_fields
    assert out.reservation_draft.policy.registered is False
    assert "기준일이 필요한 상대 날짜" in out.reservation_draft.source.evidence


def test_date_without_year_is_not_guessed():
    out = run("no_year.txt")
    assert out.ok is False and "use_date" in out.missing_fields


def test_two_different_amounts_are_not_picked():
    out = run("two_amounts.txt")
    assert "amount_krw" in out.missing_fields
    assert out.reservation_draft.amount_krw is None


def test_restaurant_arrival_deadline_and_missing_amount():
    out = run("r03_restaurant.txt", room_id="G01")
    d = out.reservation_draft
    assert d.use_time == time(18, 30)
    assert d.arrival_deadline == dt(12, 20, 18, 40)
    assert d.amount_krw is None and "amount_krw" in out.missing_fields
    assert tiers(d) == tiers(seed.R03)


# ---------- T04: 중복·충돌 (판정은 store, 여기서는 같은 키·다른 내용인지) ----------
def test_T04_same_file_twice_gives_identical_draft():
    a, b = run("r01_stay.txt"), run("r01_stay.txt")
    assert a.reservation_draft == b.reservation_draft
    assert a.reservation_draft.dedupe_key == b.reservation_draft.dedupe_key


def test_T04_same_ref_different_amount_has_same_key_different_content():
    a, b = run("r01_stay.txt").reservation_draft, run("r01_amount_changed.txt").reservation_draft
    assert a.dedupe_key == b.dedupe_key  # 같은 예약 번호
    assert (a.amount_krw, b.amount_krw) == (240_000, 260_000)  # 덮어쓸지 말지는 check_duplicate 가 판정


# ---------- T17: 변경 확인서 ----------
def test_T17_updated_confirmation_changes_only_add_person_deadline():
    old, new = run("r01_stay.txt").reservation_draft, run("r01_updated.txt").reservation_draft
    assert old.dedupe_key == new.dedupe_key
    assert new.policy.add_person.guaranteed_until == dt(12, 11, 17)
    assert tiers(old) == tiers(new) and old.amount_krw == new.amount_krw


# ---------- T28: 반복 실행 ----------
def test_repeat_10_times_same_result():
    dumps = {run("r02_experience.pdf", room_id="G01").reservation_draft.model_dump_json() for _ in range(10)}
    assert len(dumps) == 1


# ---------- 파일 접근·형식 ----------
def test_file_outside_allowed_dirs_is_denied(tmp_path):
    outside = tmp_path / "secret.txt"
    outside.write_text("상품명: x", encoding="utf-8")
    out = extract_reservation(ExtractIn(actor_id="u_user", file_path=str(outside)))
    assert out.ok is False and out.error_code == ErrorCode.PERMISSION_DENIED
    assert "secret" not in (out.error or "")


def test_missing_file_and_unsupported_type(tmp_path, monkeypatch):
    monkeypatch.setenv("EXTRACT_ALLOWED_DIRS", str(tmp_path))
    assert run_path(tmp_path / "없음.txt").error_code == ErrorCode.NOT_FOUND
    (tmp_path / "a.hwp").write_bytes(b"x")
    assert run_path(tmp_path / "a.hwp").error_code == ErrorCode.INVALID_INPUT


def run_path(path: Path):
    return extract_reservation(ExtractIn(actor_id="u_user", file_path=str(path)))


# ---------- 이미지 (전사 백엔드는 빌더 확정 후 연결, 여기서는 가짜 백엔드) ----------
@pytest.fixture
def image_env(tmp_path, monkeypatch):
    import os

    monkeypatch.setenv("EXTRACT_ALLOWED_DIRS", os.pathsep.join([str(tmp_path), str(SAMPLES)]))
    monkeypatch.setenv("EXTRACT_CACHE_DIR", str(tmp_path / "cache"))
    img = tmp_path / "r01.png"
    img.write_bytes(b"\x89PNG fake image bytes")
    yield img
    reader.set_transcriber(None)


def test_image_without_backend_is_tool_failure(image_env):
    out = run_path(image_env)
    assert out.ok is False and out.error_code == ErrorCode.TOOL_FAILURE


def test_T01_image_gives_same_values_as_text_and_is_cached(image_env):
    calls = []

    def fake(data, mime):
        calls.append(mime)
        return (SAMPLES / "r01_stay.txt").read_text(encoding="utf-8")

    reader.set_transcriber(fake, "fake")
    first, second = run_path(image_env), run_path(image_env)
    text = run("r01_stay.txt").reservation_draft

    assert first.reservation_draft.source.kind == SourceKind.IMAGE
    for field in ("use_date", "use_end_date", "party_size", "amount_krw", "policy"):
        assert getattr(first.reservation_draft, field) == getattr(text, field)
    assert first.reservation_draft == second.reservation_draft
    assert calls == ["image/png"]  # 두 번째는 캐시 사용


def test_failed_or_empty_transcription_is_not_cached(image_env):
    reader.set_transcriber(lambda d, m: "   ", "empty")
    assert run_path(image_env).error_code == ErrorCode.INVALID_INPUT

    def boom(d, m):
        raise RuntimeError("api down")

    reader.set_transcriber(boom, "boom")
    assert run_path(image_env).error_code == ErrorCode.TOOL_FAILURE
    assert not list((image_env.parent / "cache").glob("*")) if (image_env.parent / "cache").exists() else True


# ---------- parse_event (모의 연동) ----------
IMPORT_001 = {**seed.EVENTS[0], "name": "제주 렌터카", "use_date": "2026-12-20", "use_end_date": "2026-12-22"}


def test_parse_event_matches_seed_R06():
    out = parse_event(ParseEventIn(actor_id="u_user", event_id="IMPORT-001", payload=IMPORT_001))
    d = out.reservation_draft

    assert out.ok
    assert d.location.kind == LocationKind.UNASSIGNED  # 저장 위치 선택 전까지 개인에게만
    assert (d.id, d.external_ref, d.use_date, d.use_end_date) == ("R06", "SIM-CAR-006", date(2026, 12, 20), date(2026, 12, 22))
    assert d.source.kind == SourceKind.EVENT and d.source.simulated is True
    assert d.policy.registered is False and "policy.cancel" in out.missing_fields


def test_parse_event_same_event_twice_same_key():
    a = parse_event(ParseEventIn(actor_id="u_user", event_id="IMPORT-001", payload=IMPORT_001))
    b = parse_event(ParseEventIn(actor_id="u_user", event_id="IMPORT-001", payload=IMPORT_001))
    assert a.reservation_draft.dedupe_key == b.reservation_draft.dedupe_key


def test_parse_event_update_add_person_deadline():
    payload = {"external_ref": "STAY-2026-0001", "name": "제주 숙소", "use_date": "2026-12-20",
               "policy": {"cancel": [{"deadline": "2026-12-10T18:00:00+09:00", "fee_krw": 0}],
                          "add_person": {"guaranteed_until": "2026-12-11T17:00:00+09:00", "extra_fee_krw": 30000}}}
    d = parse_event(ParseEventIn(actor_id="u_user", event_id="UPDATE-001", payload=payload)).reservation_draft
    assert d.policy.add_person.guaranteed_until == dt(12, 11, 17)
    assert d.dedupe_key == run("r01_stay.txt").reservation_draft.dedupe_key  # 같은 예약 번호 → 같은 키


def test_parse_event_without_use_date_fails():
    out = parse_event(ParseEventIn(actor_id="u_user", event_id="X", payload={"name": "무언가"}))
    assert out.ok is False and out.error_code == ErrorCode.MISSING_INFO


def test_parse_event_without_name_uses_placeholder_and_reports():
    out = parse_event(ParseEventIn(actor_id="u_user", event_id="X", payload={"use_date": "2026-12-20"}))
    assert out.reservation_draft.name == UNNAMED and "name" in out.missing_fields


# ---------- 정식 테스트 자료 (testdata/, 정우진 님 작성) ----------
TESTDATA = Path(__file__).resolve().parents[1] / "testdata"
OFFICIAL = {
    "R01": "R01/confirmation.txt",
    "R02": "R02/confirmation.pdf",
    "R03": "R03/restaurant.pdf",
    "R04": "R04/busan-stay.pdf",
    "R05": "R05/gangneung-stay.pdf",
}
_COMPARED = ["name", "use_date", "use_end_date", "use_time", "party_size", "amount_krw",
             "min_participants", "arrival_deadline"]


@pytest.mark.parametrize("rid", sorted(OFFICIAL))
def test_official_testdata_matches_seed(rid):
    out = extract_reservation(ExtractIn(actor_id="u_user", file_path=str(TESTDATA / OFFICIAL[rid])))
    d, s = out.reservation_draft, getattr(seed, rid)

    assert out.ok
    for k in _COMPARED:
        assert getattr(d, k) == getattr(s, k), k
    assert tiers(d) == tiers(s)
    assert d.policy.registered == s.policy.registered
    assert d.policy.add_person == s.policy.add_person
    assert d.external_ref == rid  # '예약 ID' 를 업체 예약번호로 읽어 같은 예약 판정(T04)에 쓴다


def test_official_unregistered_cancel_policy_is_reported_not_guessed():
    out = extract_reservation(ExtractIn(actor_id="u_user", file_path=str(TESTDATA / OFFICIAL["R04"])))
    assert out.reservation_draft.policy.registered is False and out.reservation_draft.policy.cancel == []
    assert "policy.cancel" in out.missing_fields
    assert "미등록" in out.reservation_draft.source.evidence


def test_official_cancellation_confirmation_is_not_a_new_reservation():
    out = extract_reservation(ExtractIn(actor_id="u_user", file_path=str(TESTDATA / "R01/cancellation-confirmation.txt")))
    assert out.ok is False and out.reservation_draft is None


def test_mock_event_with_only_booking_ref_gets_details_from_mock_provider():
    # 시나리오의 실제 이벤트(seed.EVENTS[0])는 예약번호만 담고 있다 → 상세는 모의 연동 업체에서
    out = parse_event(ParseEventIn(actor_id="u_user", event_id="IMPORT-001", payload=dict(seed.EVENTS[0])))
    d, s = out.reservation_draft, seed.R06_AFTER_IMPORT
    assert out.ok
    assert (d.id, d.name, d.use_date, d.use_end_date, d.external_ref) == (s.id, s.name, s.use_date, s.use_end_date, s.external_ref)
    assert d.location.kind == LocationKind.UNASSIGNED and d.owner_id == s.owner_id
    assert d.source.simulated is True and d.policy.registered is False
    assert out.record.after["filled_from_mock_provider"]


def test_real_event_is_never_filled_from_mock_provider():
    payload = {**seed.EVENTS[0], "simulated": False}
    out = parse_event(ParseEventIn(actor_id="u_user", event_id="IMPORT-001", payload=payload))
    assert out.ok is False and "use_date" in out.missing_fields


# ---------- 코드리뷰 후속 수정 ----------
BASE_DOC = "예약명: 테스트 숙소\n이용일: 2026-12-20\n결제 금액: 100,000원\n\n[취소 조건]\n{lines}\n"


def test_free_and_amount_on_same_line_is_not_treated_as_free(tmp_path, monkeypatch):
    from mcp_server.extract.parser import parse_text
    p = parse_text(BASE_DOC.format(lines="- 2026-12-11 18:00 전까지 취소: 무료 취소 불가, 수수료 30,000원"))
    assert p.values["cancel"] == [] and p.values["policy_complete"] is False
    assert "policy.cancel" in p.missing


def test_free_with_no_amount_still_zero_fee():
    from mcp_server.extract.parser import parse_text
    p = parse_text(BASE_DOC.format(lines="- 2026-12-10 18:00 전까지 취소: 무료"))
    assert [t["fee_krw"] for t in p.values["cancel"]] == [0]


def test_hours_before_is_not_read_as_clock_time():
    from mcp_server.extract.parser import find_time
    assert find_time("2026-12-10 전까지 취소: 무료 (3시간 전 접수)") is None
    assert find_time("2026-12-10 3시 전까지") is not None


def test_cp949_text_is_readable(tmp_path, monkeypatch):
    monkeypatch.setenv("EXTRACT_ALLOWED_DIRS", str(tmp_path))
    f = tmp_path / "ansi.txt"
    f.write_bytes(BASE_DOC.format(lines="- 2026-12-10 18:00 전까지 취소: 무료").encode("cp949"))
    assert "테스트 숙소" in reader.load_document(str(f)).text


# ---------- 이미지: 테스트 모드(동봉 자료 대조) / 운영 모드 ----------
R01_IMG = Path(__file__).resolve().parents[1] / "testdata" / "R01"


@pytest.fixture
def no_backend(monkeypatch):
    monkeypatch.setenv("EXTRACT_CACHE_DIR", str(Path(__file__).parent / ".nocache"))
    reader.set_transcriber(None)
    yield
    reader.set_transcriber(None)


def test_bundled_image_is_rejected_in_production_mode(no_backend, monkeypatch):
    monkeypatch.delenv("EXTRACT_FIXTURE_MODE", raising=False)
    out = run_path(R01_IMG / "confirmation.png")
    assert out.ok is False and out.error_code == ErrorCode.TOOL_FAILURE and "전사 백엔드" in out.error


@pytest.mark.parametrize("value", ["0", "", "no"])
def test_fixture_mode_off_values_do_not_enable(no_backend, monkeypatch, value):
    monkeypatch.setenv("EXTRACT_FIXTURE_MODE", value)
    assert run_path(R01_IMG / "confirmation.png").ok is False


def test_fixture_mode_bundled_image_matches_text_result(no_backend, monkeypatch):
    monkeypatch.setenv("EXTRACT_FIXTURE_MODE", "1")
    img = run_path(R01_IMG / "confirmation.png")
    txt = run_path(R01_IMG / "confirmation.txt")
    assert img.ok and img.reservation_draft.source.kind == SourceKind.IMAGE
    a, b = img.reservation_draft, txt.reservation_draft
    for k in _COMPARED:
        assert getattr(a, k) == getattr(b, k), k
    assert tiers(a) == tiers(b) and a.policy == b.policy and img.missing_fields == txt.missing_fields


def test_fixture_mode_masked_and_conflicting_images(no_backend, monkeypatch):
    monkeypatch.setenv("EXTRACT_FIXTURE_MODE", "1")
    masked = run_path(R01_IMG / "missing-free-cancellation-date.png")
    assert masked.ok and "policy.cancel" in masked.missing_fields and masked.reservation_draft.policy.registered is False
    changed = run_path(R01_IMG / "conflicting-amount.png")
    assert changed.ok and changed.reservation_draft.amount_krw == 250000


def test_fixture_mode_unknown_image_is_still_rejected(no_backend, monkeypatch, tmp_path):
    monkeypatch.setenv("EXTRACT_FIXTURE_MODE", "1")
    monkeypatch.setenv("EXTRACT_ALLOWED_DIRS", str(tmp_path))
    img = tmp_path / "other.png"
    img.write_bytes(b"\x89PNG not a bundled image")
    out = run_path(img)
    assert out.ok is False and out.error_code == ErrorCode.TOOL_FAILURE


def test_real_transcriber_takes_precedence_over_fixture_mode(no_backend, monkeypatch):
    monkeypatch.setenv("EXTRACT_FIXTURE_MODE", "1")
    monkeypatch.setenv("EXTRACT_CACHE_DIR", str(Path(__file__).parent / ".nocache2"))
    reader.set_transcriber(lambda d, m: "상품명: 가짜\n이용일: 2026-12-20\n결제 금액: 1,000원", "fake2")
    try:
        out = run_path(R01_IMG / "confirmation.png")
        assert out.ok and out.reservation_draft.name == "가짜"
    finally:
        import shutil
        shutil.rmtree(Path(__file__).parent / ".nocache2", ignore_errors=True)


# ---------- 허용 폴더 ----------
def test_default_allowed_dirs_is_uploads_only(monkeypatch):
    monkeypatch.delenv("EXTRACT_ALLOWED_DIRS", raising=False)
    assert reader.allowed_dirs() == [(reader.ROOT / "uploads").resolve()]


def test_extra_dirs_are_added_not_replacing_uploads(monkeypatch, tmp_path):
    monkeypatch.setenv("EXTRACT_ALLOWED_DIRS", str(tmp_path))
    dirs = reader.allowed_dirs(extra=[str(SAMPLES)])
    assert (reader.ROOT / "uploads").resolve() in dirs and tmp_path.resolve() in dirs and SAMPLES.resolve() in dirs


def test_tests_and_testdata_dirs_denied_by_default(monkeypatch):
    monkeypatch.delenv("EXTRACT_ALLOWED_DIRS", raising=False)
    for f in (SAMPLES / "r01_stay.txt", R01_IMG / "confirmation.txt"):
        out = run_path(f)
        assert out.ok is False and out.error_code == ErrorCode.PERMISSION_DENIED


# ---------- '이후' 취소 구간은 뒤집어 저장하지 않는다 ----------
@pytest.mark.parametrize("line", [
    "- 12/11 18:00 이후 취소: 30,000원",
    "- 2026-12-11 18:00 이후 취소: 수수료 30,000원",
    "- 2026-12-11 18:00 부터 취소: 수수료 30,000원",
])
def test_after_deadline_tier_is_not_inverted(line):
    from mcp_server.extract.parser import parse_text
    p = parse_text(BASE_DOC.format(lines="- 2026-12-10 18:00 전까지 취소: 무료\n" + line))
    assert [t["fee_krw"] for t in p.values["cancel"]] == [0]  # '이후' 줄은 구간으로 만들지 않는다
    assert p.values["policy_complete"] is False and "policy.cancel" in p.missing


def test_after_deadline_only_policy_is_incomplete_via_tool(tmp_path, monkeypatch):
    monkeypatch.setenv("EXTRACT_ALLOWED_DIRS", str(tmp_path))
    f = tmp_path / "after.txt"
    f.write_text(BASE_DOC.format(lines="- 2026-12-11 18:00 이후 취소: 30,000원"), encoding="utf-8")
    out = run_path(f)
    d = out.reservation_draft
    assert out.ok and d.policy.cancel == [] and d.policy.registered is False
    assert "policy.cancel" in out.missing_fields and "이후" in d.source.evidence


def test_before_deadline_wording_still_parsed():
    from mcp_server.extract.parser import parse_text
    p = parse_text(BASE_DOC.format(lines="- 이후 수수료: 2026-12-11 18:00 전까지 30,000원"))
    assert [t["fee_krw"] for t in p.values["cancel"]] == [30000] and p.values["policy_complete"] is True


# ---------- 이용 종료 시각 ----------
def _period(v):
    from mcp_server.extract.parser import parse_text
    return parse_text(f"상품명: 숙소\n이용 기간: {v}\n").values


def test_period_with_start_and_end_times():
    v = _period("2026-12-20 15:00 ~ 2026-12-22 11:00")
    assert (v["use_date"], v["use_end_date"], v["use_time"], v["use_end_time"]) == (date(2026, 12, 20), date(2026, 12, 22), time(15), time(11))


def test_period_times_in_parentheses_and_single_date():
    v = _period("2026-12-20 ~ 2026-12-22 (15:00 ~ 11:00)")
    assert (v["use_time"], v["use_end_time"]) == (time(15), time(11))
    v = _period("2026-12-20 15:00 ~ 11:00")
    assert (v["use_time"], v["use_end_time"], v.get("use_end_date")) == (time(15), time(11), None)


def test_period_single_time_and_no_time_stay_backward_compatible():
    v = _period("2026-12-21 10:00")
    assert v["use_time"] == time(10) and "use_end_time" not in v
    v = _period("2026-12-20 ~ 2026-12-22")
    assert "use_time" not in v and "use_end_time" not in v
    v = _period("2026-12-20 ~ 2026-12-22 11:00")
    assert "use_time" not in v and v["use_end_time"] == time(11)


def test_period_three_times_is_ambiguous():
    from mcp_server.extract.parser import parse_text
    p = parse_text("상품명: 숙소\n이용 기간: 2026-12-20 15:00 ~ 2026-12-22 11:00 (조식 08:00)\n")
    assert "use_time" not in p.values and "use_end_time" not in p.values and "use_time" in p.missing


def test_end_time_reaches_draft_and_roundtrips():
    from contracts.models import Reservation
    out = run_path(SAMPLES / "r01_stay.txt")
    d = out.reservation_draft
    assert d.use_end_time is None  # 기존 샘플은 종료 시각이 없다
    assert Reservation.model_validate_json(d.model_dump_json()) == d
    legacy = d.model_dump(mode="json"); legacy.pop("use_end_time")
    assert Reservation.model_validate(legacy).use_end_time is None  # 구버전 저장분과 호환
    with_end = d.model_copy(update={"use_end_time": time(11)})
    assert Reservation.model_validate_json(with_end.model_dump_json()).use_end_time == time(11)


def test_extra_dirs_argument_is_applied_to_actual_read(monkeypatch, tmp_path):
    monkeypatch.delenv("EXTRACT_ALLOWED_DIRS", raising=False)
    f = tmp_path / "ok.txt"
    f.write_text(BASE_DOC.format(lines="- 2026-12-10 18:00 전까지 취소: 무료"), encoding="utf-8")
    with pytest.raises(reader.ReadError) as e:
        reader.load_document(str(f))
    assert e.value.code == "permission_denied"
    assert "테스트 숙소" in reader.load_document(str(f), extra_dirs=[str(tmp_path)]).text
