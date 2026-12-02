"""웹 진입점을 통해 F06/F08 및 T25와 MCP 전달을 검증한다."""
from contextlib import contextmanager
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest
from fastapi.testclient import TestClient

from contracts import clock, seed
from web.app import create_app
from web.materials import FIXTURES


@pytest.fixture
def browser(monkeypatch):
    for key in ("BE_AGENT_URL", "BE_AGENT_TOKEN", "BE_TEST_CONTROLS", "BE_STORE_MODE"):
        monkeypatch.delenv(key, raising=False)
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        yield client
    clock.reset()


def test_T25_from_browser_buttons_and_upload(browser):
    browser.get("/api/state")
    for kind in ("guide_management_page", "cancel_intent", "user_reported_done"):
        result = browser.post("/api/actions", json={"reservation_id":"R01","kind":kind})
        assert result.status_code == 200
        record = result.json()["actions"][-1]
        assert record["kind"] == kind and not record["evidence"] and not record["vendor_confirmed"]
    procedure = {"purpose":"confirmation","reservation_id":"R01"}
    content = (FIXTURES/"R01/cancellation-confirmation.txt").read_bytes()
    bad = browser.post("/api/upload", data=procedure, files={"file":("cancellation-confirmation.txt", b"cancelled")})
    assert bad.status_code == 400 and len(browser.get("/api/state").json()["actions"]) == 3
    for _ in range(2):
        done = browser.post("/api/upload", data=procedure, files={"file":("renamed.txt", content)})
        assert done.status_code == 200
        assert len(done.json()["actions"]) == 4
        evidence = done.json()["actions"][-1]
        assert evidence["kind"] == "confirmation_evidence" and evidence["evidence"]["simulated"]
        assert not evidence["vendor_confirmed"]
    assert len(browser.get("/api/state").json()["actions"]) == 4


def test_calculation_clock_and_upload_handling(browser):
    row = {"text":"제주 숙소 취소 수수료"}
    assert "0원" in browser.post("/api/chat", json=row).json()["messages"][-1]["text"]
    moved = browser.post("/api/test/set-clock", json={"at":"2026-12-10T18:00:00"}).json()
    assert moved["now"].endswith("18:00:00+09:00")
    assert "스케줄러" in moved["notice"]
    assert "30,000원" in browser.post("/api/chat", json=row).json()["messages"][-1]["text"]
    files = browser.get("/api/fixtures").json()["files"]
    for f in files:
        assert browser.get(f["url"]).status_code == 200
    # 추출기가 연결되어 있으므로 예약 확인서가 아닌 파일은 분석 실패로 거부된다.
    reply = browser.post("/api/upload", files={"file":("unrelated.txt", b"unseen")})
    assert reply.status_code == 400 and "예약 정보를 찾지 못했습니다" in reply.json()["detail"]
    # 이미지 전사 백엔드는 아직 없다: 성공한 것처럼 보이지 않고 안내와 함께 거부한다.
    image = browser.post("/api/upload", files={"file":("renamed.png",(FIXTURES/"R01/confirmation.png").read_bytes())})
    assert image.status_code == 400 and "전사 백엔드" in image.json()["detail"]
    # 텍스트 확인서는 실제로 분석되어 예약 초안 안내가 돌아온다.
    parsed = browser.post("/api/upload", files={"file":("renamed.txt",(FIXTURES/"R01/confirmation.txt").read_bytes())})
    assert parsed.status_code == 200
    assert parsed.json()["messages"][-1]["source"] == "extract_reservation"
    assert "분석된 예약 초안" in parsed.json()["notice"]
    assert browser.post("/api/test/reset", json={}).json()["now"] == seed.BASE_TIME.isoformat()


def test_image_upload_in_explicit_fixture_mode(browser, monkeypatch):
    monkeypatch.setenv("EXTRACT_FIXTURE_MODE", "1")
    ok = browser.post("/api/upload", files={"file":("renamed.png",(FIXTURES/"R01/confirmation.png").read_bytes())})
    assert ok.status_code == 200 and "분석된 예약 초안" in ok.json()["notice"]
    other = browser.post("/api/upload", files={"file":("x.png", b"PNG unknown")})
    assert other.status_code == 400 and "동봉 이미지만" in other.json()["detail"]


def test_mcp_group_delivery_reaches_web_once(browser):
    browser.post("/api/room", json={"room_id":"G01"})
    payload = {"jsonrpc":"2.0","id":1,"method":"tools/call","params":{
        "name":"send_card","arguments":{"args":{"actor_id":seed.USER,"room_id":"G01","card_type":"cost",
        "reservation_id":"R02","data":{"label":"예약 수수료","fee_krw":20000}, "dedupe_key":"unique-event"}}}}
    headers = {"Accept":"application/json, text/event-stream"}
    for repeated in [False, True]:
        response = browser.post("/mcp/", json=payload, headers=headers).json()["result"]
        assert not response["isError"]
        output = json.loads(response["content"][0]["text"])
        assert output["delivered"] and output["deduplicated"] == repeated
    messages = browser.get("/api/state").json()["messages"]
    assert len(messages) == 1 and messages[0]["payload"]["fee_krw"] == 20000
    assert not browser.post("/api/room", json={"room_id":None}).json()["messages"]


def test_session_and_room_scope(browser):
    assert browser.post("/api/room", json={"room_id":"G03"}).status_code == 403
    assert browser.post("/api/chat", json={"text":"조회","actor_id":seed.JISU}).status_code == 422
    browser.post("/api/test/switch-user",json={"actor_id":seed.JISU})
    assert browser.post("/api/chat",json={"text":"조회","reservation_id":"R04"}).status_code == 403
    browser.cookies.clear()
    assert browser.get("/api/state").json()["actor_id"] == seed.USER


def test_test_controls_can_be_disabled(monkeypatch):
    monkeypatch.setenv("BE_TEST_CONTROLS","0")
    with TestClient(create_app()) as client:
        assert not client.get("/api/state").json()["test_mode"]
        assert client.post("/api/test/set-clock", json={"at":"2026-12-10T20:00:00"}).status_code == 403
        assert client.get("/api/fixtures").status_code == 403
    clock.reset()


@contextmanager
def local_agent():
    seen = []
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"text":"로컬 테스트 어댑터 응답"}).encode())
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1",0),Handler)
    thread=Thread(target=server.serve_forever,daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/chat",seen
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_agent_adapter_passes_authorized_context(browser,monkeypatch):
    with local_agent() as (url, seen):
        monkeypatch.setenv("BE_AGENT_URL", url)
        browser.post("/api/room", json={"room_id":"G01"})
        r = browser.post("/api/chat", json={"text":"예약을 확인해줘","reservation_id":"R02"}).json()
        assert seen == [{"actor_id":seed.USER,"room_id":"G01","text":"예약을 확인해줘","reservation_id":"R02"}]
        assert r["messages"][-1]["source"] == "배포 에이전트"
