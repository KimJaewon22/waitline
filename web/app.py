"""심사용 로컬 웹 서버. 세션의 사용자와 방을 기준으로 화면과 도구 호출을 연결한다."""
from contextlib import asynccontextmanager
from datetime import datetime
import json
import os
from hashlib import sha256
from hmac import compare_digest
from pathlib import Path
from secrets import token_urlsafe
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from contracts import seed
from contracts.execution_log import ExecutionRecord
from contracts.tool_specs import MockEventIn
from mcp_server.chat import tools as chat_tools
from mcp_server.chat.service import demo
from mcp_server.delivery import adapters, ics
from contracts.models import Reservation
from mcp_server.server import build_server
from mcp_server.store import tools as store_tools
from . import conversation, drafts, materials, next_actions

WEB = Path(__file__).resolve().parent
MAX_FILE = 8 * 1024 * 1024


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Room(Body):
    room_id: str | None = None


class Switch(Body):
    actor_id: Literal["u_user", "u_jisu", "u_minsu", "u_mom"]


class Reply(Body):
    reservation_id: str
    target_id: str


class Clock(Body):
    at: datetime


class Message(Body):
    text: str = Field(min_length=1, max_length=4000)
    reservation_id: str | None = None


class Action(Body):
    reservation_id: str
    kind: Literal["guide_management_page", "cancel_intent", "user_reported_done"]


class Placement(Room):
    reservation_id: Literal["R06"]


def create_app():
    controls = os.getenv("BE_TEST_CONTROLS", "1") != "0"
    sessions = {}
    mcp = build_server(use_store=demo.store_mode == "team")
    mcp.settings.streamable_http_path = "/"
    mcp.settings.stateless_http = True
    mcp.settings.json_response = True
    mcp_app = mcp.streamable_http_app()

    @asynccontextmanager
    async def lifespan(_app):
        demo.reset()
        async with mcp.session_manager.run():
            yield

    app = FastAPI(title="예약 도우미 · 팀 시연", lifespan=lifespan)
    app.mount("/mcp", mcp_app)

    @app.middleware("http")
    async def session(request, call_next):
        # 시연용 로컬 서버에 다른 웹페이지가 제어 요청을 보내는 것은 허용하지 않는다.
        origin = request.headers.get("origin")
        if request.method not in {"GET", "HEAD", "OPTIONS"} and origin and urlsplit(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "현재 시연 화면에서 다시 요청해 주세요."}, status_code=403)
        if request.url.path.startswith("/mcp"):
            expected = os.getenv("BE_MCP_TOKEN")
            trusted = bool(expected and compare_digest(request.headers.get("authorization", ""), "Bearer " + expected))
            bound_actor = os.getenv("BUILDER_ACTOR_ID") if trusted else None
            view = sessions.get(request.cookies.get("be_chat_session"))
            if not trusted and view is None:
                return JSONResponse({"detail": "인증된 세션이 필요합니다."}, status_code=403)
            if (not trusted or bound_actor) and request.method == "POST":
                try:
                    body = json.loads(await request.body())
                except (ValueError, UnicodeDecodeError):
                    return JSONResponse({"detail": "잘못된 MCP 요청입니다."}, status_code=400)
                if not isinstance(body, dict):
                    return JSONResponse({"detail": "잘못된 MCP 요청입니다."}, status_code=400)
                if body.get("method") == "tools/call":
                    params = body.get("params")
                    arguments = params.get("arguments") if isinstance(params, dict) else None
                    args = arguments.get("args") if isinstance(arguments, dict) else None
                    if not isinstance(args, dict):
                        return JSONResponse({"detail": "잘못된 MCP 도구 요청입니다."}, status_code=400)
                    if trusted:
                        # 토큰 호출이어도 서버가 정한 actor와 다른 actor_id는 거절한다(프롬프트 주입 방지).
                        if args.get("actor_id") != bound_actor:
                            return JSONResponse({"detail": "서버가 정한 사용자와 다른 요청입니다."}, status_code=403)
                    elif args.get("actor_id") != view["actor_id"] or args.get("room_id") != view["room_id"]:
                        return JSONResponse({"detail": "현재 채팅 세션과 다른 요청입니다."}, status_code=403)
            return await call_next(request)
        if not request.url.path.startswith("/api/"):
            return await call_next(request)
        key = request.cookies.get("be_chat_session")
        fresh = key not in sessions
        if fresh:
            key = token_urlsafe(24)
            sessions[key] = {"actor_id": seed.USER, "room_id": None}
        request.state.view = sessions[key]
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        if fresh:
            response.set_cookie("be_chat_session", key, httponly=True, samesite="strict", path="/")
        return response

    @app.exception_handler(PermissionError)
    async def forbidden(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=403)

    @app.exception_handler(ValueError)
    async def bad_request(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(RuntimeError)
    async def upstream_failed(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=503)

    def checked_controls():
        if not controls:
            raise HTTPException(403, "이 실행 환경에서는 심사용 테스트 도구를 껐습니다.")

    def state(view, notice=""):
        actor, room = view["actor_id"], view["room_id"]
        if demo.store_mode == "team":
            demo.deliver_wait_outbox()
        raw = demo.state(actor, room)
        names = {u.id: u.name for u in seed.USERS}
        rows = raw["overview"]
        messages = []
        for notification in raw["messages"]:
            data = notification["content"]
            sender = data.get("sender", "assistant")
            kind = sender if sender in ("user", "assistant") else "notice"
            text = data.get("text", "")
            card = data.get("card")
            if not text and not card:
                # MCP callers may also deliver calc-specific card data.
                text = data.get("label") or data.get("message") or "새 알림 카드가 도착했습니다."
            messages.append({"id": notification["id"], "kind": kind, "text": text,
                             "card": card, "payload": data, "card_type": notification["card_type"],
                             "source": data.get("source", ""), "actor_id": data.get("actor_id"),
                             "author": names.get(data.get("actor_id"), "참여자"),
                             "sent_at": notification["sent_at"]})
        guidance = {r["id"]: next_actions.for_visible_reservation(actor, room, r) for r in rows}
        draft = view.get("_draft")
        return {"actor_id": actor, "room_id": room, "next_actions": guidance,
                "draft": {"name": draft.reservation.name} if draft else None, "actors": raw["users"], "rooms": raw["rooms"], "now": raw["now"],
                "reservations": rows, "messages": messages, "actions": raw["actions"],
                "logs": raw["logs"], "notice": notice, "test_mode": controls,
                "pending": [r for r in rows if r["location"]["kind"] == "unassigned"],
                "agent_connected": bool(os.getenv("BE_AGENT_URL")),
                "store_mode": demo.store_mode, "delivery_channels": adapters.channels()}

    @app.get("/")
    def home():
        return FileResponse(WEB / "index.html")

    @app.get("/web-assets/{asset}")
    def asset(asset: str):
        if asset not in ("style.css", "chat.js"):
            raise HTTPException(404)
        return FileResponse(WEB / asset)

    @app.get("/api/state")
    def get_state(request: Request):
        return state(request.state.view)

    @app.post("/api/room")
    def change_room(request: Request, body: Room):
        view = request.state.view
        demo.state(view["actor_id"], body.room_id)
        if view["room_id"] != body.room_id:
            view.pop("_draft", None)
        view["room_id"] = body.room_id
        return state(view)

    @app.post("/api/test/switch-user")
    def switch(request: Request, body: Switch):
        checked_controls()
        request.state.view.pop("_draft", None)
        request.state.view.update(actor_id=body.actor_id, room_id=None)
        return state(request.state.view)

    @app.post("/api/test/set-clock")
    def set_clock(request: Request, body: Clock):
        checked_controls()
        result = demo.set_clock(body.at)
        view = request.state.view
        demo.log_result(view["actor_id"], view["room_id"], ExecutionRecord(
            tool="set_clock", actor_id=view["actor_id"], input_summary=result["now"], ok=True,
            after={"scheduler_ran": result["scheduler_ran"], "message": result["message"]}))
        return state(view, result["message"])

    @app.post("/api/test/inject-event")
    def inject(request: Request):
        checked_controls()
        view = request.state.view
        result = chat_tools.inject_mock_event(MockEventIn(actor_id=view["actor_id"], room_id=view["room_id"], event_id=seed.EVENTS[0]["event_id"]))
        if not result.ok:
            raise HTTPException(403 if result.error_code == "permission_denied" else 400, result.error)
        notice = "이미 수신한 이벤트입니다." if result.deduplicated else "모의 예약을 개인 채팅에 수신했습니다."
        return state(view, notice)

    @app.post("/api/place")
    def place(request: Request, body: Placement):
        checked_controls()
        view = request.state.view
        if view["room_id"] is not None:
            raise PermissionError("개인 채팅에서 저장 위치를 선택해 주세요.")
        demo.place_event(view["actor_id"], body.room_id)
        return state(view, "예약의 저장 위치를 반영했습니다.")

    @app.post("/api/test/reset")
    def reset(request: Request):
        checked_controls()
        demo.reset_test(request.state.view["actor_id"])
        for other in list(sessions.values()):
            other.pop("_draft", None)
        request.state.view.update(actor_id=seed.USER, room_id=None)
        return state(request.state.view, "테스트 예약과 시각, 처리 이력을 초기 상태로 복원했습니다.")

    @app.post("/api/chat")
    def chat(request: Request, body: Message):
        view = request.state.view.copy()
        draft = request.state.view.get("_draft")
        key = request.cookies.get("be_chat_session") or ""
        # 세션과 방 단위로 안정적인 값. 쿠키 자체는 밖으로 내보내지 않는다.
        conversation_id = "c_" + sha256(f"{key}|{view['room_id'] or ''}".encode()).hexdigest()[:16]
        conversation.respond(view["actor_id"], view["room_id"], body.text, body.reservation_id,
                             conversation_id=conversation_id,
                             draft_id=draft.draft_id if draft and (draft.actor_id, draft.room_id) == (view["actor_id"], view["room_id"]) else None)
        return state(view)

    @app.post("/api/request-reply")
    def request_reply(request: Request, body: Reply):
        view = request.state.view.copy()
        receipt = next_actions.request_reply(view["actor_id"], view["room_id"],
                                        body.reservation_id, body.target_id)
        return state(view, receipt)

    @app.post("/api/actions")
    def action(request: Request, body: Action):
        view = request.state.view.copy()
        record = conversation.action(view["actor_id"], view["room_id"], body.reservation_id, body.kind)
        result = state(view, conversation.ACTION_LABELS[body.kind])
        result["management_url"] = record.get("management_page_url")
        if result["management_url"]:
            result["notice"] = "안내에서 업체 관리 페이지를 열 수 있습니다."
        return result

    @app.post("/api/upload")
    def upload(request: Request, file: UploadFile = File(...), purpose: str = Form("reservation"),
               reservation_id: str | None = Form(None)):
        data = file.file.read(MAX_FILE + 1)
        if len(data) > MAX_FILE:
            raise HTTPException(413, "첨부파일은 8MB까지 올릴 수 있어요.")
        view = request.state.view.copy()
        staged = []
        try:
            notice = materials.upload(view["actor_id"], view["room_id"], file.filename or "", data,
                                      purpose, reservation_id, controls, on_draft=staged.append)
        except (ValueError, PermissionError) as exc:
            demo.log_result(view["actor_id"], view["room_id"], ExecutionRecord(
                tool="attachment_check", actor_id=view["actor_id"], input_summary="첨부 검증",
                ok=False, error=str(exc)))
            raise
        live = request.state.view
        if (live["actor_id"], live["room_id"]) == (view["actor_id"], view["room_id"]):
            if purpose == "reservation":
                live.pop("_draft", None)
            if staged:
                live["_draft"] = staged[0]
        return state(live, notice)

    @app.post("/api/save-draft")
    def save_draft(request: Request):
        view = request.state.view
        draft = view.get("_draft")
        if not draft:
            raise ValueError("먼저 예약 자료를 첨부해 주세요.")
        receipt = drafts.save(view["actor_id"], view["room_id"], draft)
        if view.get("_draft") is draft:
            view.pop("_draft", None)
        return state(view, receipt)

    def ics_response(reservations, filename):
        body = ics.build_calendar(reservations, buffer_minutes=lambda r: store_tools._buffer_minutes(r.trip_id))
        return Response(body, media_type="text/calendar; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{filename}"'})

    @app.get("/api/calendar/{reservation_id}.ics")
    def calendar_one(request: Request, reservation_id: str):
        view = request.state.view
        # 화면과 같은 권한 검사: 볼 수 없는 예약은 존재 여부도 알리지 않고 403.
        reservation = demo._reservation(view["actor_id"], view["room_id"], reservation_id, personal_overview=True)
        return ics_response([reservation], f"{reservation.id}.ics")

    @app.get("/api/calendar.ics")
    def calendar_all(request: Request):
        view = request.state.view
        rows = demo.state(view["actor_id"], view["room_id"])["reservations"]
        return ics_response([Reservation.model_validate(r) for r in rows], "reservations.ics")

    @app.get("/api/delivery-channels")
    def delivery_channels():
        return {"channels": adapters.channels()}

    @app.get("/api/fixtures")
    def fixtures():
        checked_controls()
        return {"files": [{"label": label, "url": "/api/fixture/" + key} for key, label in materials.SAMPLES.items()]}

    @app.get("/api/fixture/{case}/{name}")
    def fixture(case: str, name: str):
        checked_controls()
        key = f"{case}/{name}"
        if key not in materials.SAMPLES:
            raise HTTPException(404)
        # 원본 이름을 유지하면 저장한 파일을 시연에 그대로 다시 첨부할 수 있다.
        return FileResponse(materials.FIXTURES / key, filename=name)

    @app.post("/api/preview/chat")
    def first_preview(request: Request, body: Message):
        view = request.state.view
        if demo.store_mode == "team":
            result = store_tools.search_reservations(view["actor_id"], body.text, view["room_id"])
            if not result.ok:
                raise PermissionError("현재 채팅에서 예약을 조회할 수 없습니다.")
            rows = [r.model_dump(mode="json") for r in result.reservations]
        else:
            rows = [r for r in demo.state(view["actor_id"], view["room_id"])["reservations"]
                    if store_tools.matches_reservation_name(body.text, r["name"])]
        return {"candidates": [{k: r[k] for k in ("id", "name", "use_date", "vendor", "location")}
                               for r in rows]}

    return app
