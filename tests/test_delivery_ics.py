"""전달 채널: .ics 내보내기(구현됨)와 카카오 어댑터(계획, 목업)."""
import pytest
from fastapi.testclient import TestClient

from contracts import clock, seed
from mcp_server.delivery import adapters, ics
from web.app import create_app


def unfold(text):
    assert text.endswith("\r\n") and "\n" not in text.replace("\r\n", "")
    lines = text.split("\r\n")[:-1]
    out = []
    for line in lines:
        assert len(line.encode("utf-8")) <= 75
        if line.startswith(" "):
            out[-1] += line[1:]
        else:
            out.append(line)
    return out


def test_ics_structure_events_and_alarms():
    clock.set_now(seed.BASE_TIME)
    try:
        lines = unfold(ics.build_calendar([r for r in seed.RESERVATIONS if r.id in ("R01", "R02")]))
    finally:
        clock.reset()
    assert lines[0] == "BEGIN:VCALENDAR" and lines[-1] == "END:VCALENDAR"
    assert "VERSION:2.0" in lines
    assert lines.count("BEGIN:VEVENT") == lines.count("END:VEVENT") >= 4
    assert lines.count("BEGIN:VALARM") == lines.count("END:VALARM") >= 4
    # R01 숙박은 종일 일정이고 DTEND 는 종료일 다음 날(배타적)
    assert "DTSTART;VALUE=DATE:20261220" in lines and "DTEND;VALUE=DATE:20261223" in lines
    # R02 무료 취소 마감 12/10 18:00 KST = 09:00Z, 권장 알림은 마감 30분 전
    assert "DTSTART:20261210T090000Z" in lines
    assert "SUMMARY:[결정 기한] 제주 체험 무료 취소 마감" in lines
    assert "TRIGGER:-PT30M" in lines
    uids = [l for l in lines if l.startswith("UID:")]
    assert len(uids) == len(set(uids))


def test_ics_escapes_and_folds_long_text():
    r = seed.R01.model_copy(update={"name": "쉼표, 세미;콜론\\ 아주 긴 이름 " * 8})
    lines = unfold(ics.build_calendar([r]))
    summary = next(l for l in lines if l.startswith("SUMMARY:") and "결정" not in l)
    assert "\\," in summary and "\\;" in summary


def test_ics_has_no_unfree_tiers_as_decision_deadline():
    lines = unfold(ics.build_calendar([seed.R01]))
    # 12/11 18:00 의 유료(30,000원) 단계는 결정 기한으로 내보내지 않는다.
    assert not any("DTSTART:20261211" in l for l in lines)


@pytest.fixture
def browser(monkeypatch):
    for key in ("BE_AGENT_URL", "BE_AGENT_TOKEN", "BE_TEST_CONTROLS", "BE_STORE_MODE"):
        monkeypatch.delenv(key, raising=False)
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        yield client
    clock.reset()


def test_web_download_single_and_all(browser):
    one = browser.get("/api/calendar/R01.ics")
    assert one.status_code == 200
    assert one.headers["content-type"].startswith("text/calendar")
    assert "attachment" in one.headers["content-disposition"]
    assert "UID:R01-use@be-xx-agent" in one.text
    everything = browser.get("/api/calendar.ics")
    assert everything.status_code == 200 and "BEGIN:VCALENDAR" in everything.text


def test_web_download_respects_access(browser):
    browser.get("/api/state")
    browser.post("/api/test/switch-user", json={"actor_id": "u_jisu"})
    assert browser.get("/api/calendar/R01.ics").status_code == 403  # 사용자 개인 예약
    assert browser.get("/api/calendar/R99.ics").status_code == 403  # 존재 여부도 알리지 않음


def test_web_ui_labels_implemented_vs_planned(browser):
    html = browser.get("/").text
    assert 'class="badge done">구현됨' in html and 'class="badge plan">계획' in html
    channels = {c["channel"]: c for c in browser.get("/api/state").json()["delivery_channels"]}
    assert channels["calendar_ics"]["status_label"] == "구현됨"
    assert channels["kakao"]["status_label"] == "계획"


def test_kakao_mock_never_delivers():
    kakao = adapters.KakaoMockAdapter()
    result = kakao.send(seed.USER, "제목", "내용")
    assert not result.delivered and "계획" in result.detail
    assert kakao.status == "planned" and adapters.CalendarAdapter.status == "implemented"
