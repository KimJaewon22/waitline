"""MCP handlers used by the local chat demonstration."""
from __future__ import annotations

from contracts import clock, seed
from contracts.execution_log import ExecutionRecord
from contracts.models import Source, SourceKind, WaitTaskStatus
from contracts.tool_specs import (
    Actor, ChatOut, ErrorCode, ListWaitTasksIn, MockEventIn, ReservationOut, RunDueIn, SendCardIn,
    SendMessageIn, TestControlOut, TestResetIn, TestSetClockIn, TravelTimeIn, TravelTimeOut,
)
from mcp_server.store import tools as store_tools
from .service import DENIED, demo

TAG = "[심사용 테스트 기능]"
SCENARIO_TEXT = {
    "4.1": "R01(제주 숙소)이 없는 예약 4건(개인 1 부산, 제주방 2, 가족방 1)",
    "5.x": "R01(제주 숙소, 개인 예약)이 있는 기준 예약 5건(개인 2, 제주방 2, 가족방 1)",
    "5.1.3": "기준 5건에 제주방의 다른 여행 예약 R07을 더한 6건",
}


def _failure(model, args, tool, code, message):
    record = ExecutionRecord(tool=tool, input_summary="요청 처리 실패", actor_id=args.actor_id,
                             ok=False, error=message)
    # Rejected destination or recipient details must not be broadcast in a shared room.
    try:
        demo.log_result(args.actor_id, None, record)
    except PermissionError:
        pass
    return model(ok=False, error_code=code, error=message, record=record)


def inject_mock_event(args: MockEventIn) -> ReservationOut:
    try:
        raw = demo.inject_event(args.actor_id, args.room_id, args.event_id)
    except PermissionError:
        return _failure(ReservationOut, args, "inject_mock_event", ErrorCode.PERMISSION_DENIED, DENIED)
    except ValueError as exc:
        return _failure(ReservationOut, args, "inject_mock_event", ErrorCode.INVALID_INPUT, str(exc))
    except RuntimeError as exc:
        return _failure(ReservationOut, args, "inject_mock_event", ErrorCode.TOOL_FAILURE, str(exc))
    return ReservationOut.model_validate(raw)


def lookup_travel_time(args: TravelTimeIn) -> TravelTimeOut:
    ref = seed.TRAVEL_TEST
    try:
        demo.check_reservation(args.actor_id, args.room_id, args.destination_reservation_id)
    except PermissionError:
        return _failure(TravelTimeOut, args, "lookup_travel_time", ErrorCode.PERMISSION_DENIED, DENIED)
    except RuntimeError as exc:
        return _failure(TravelTimeOut, args, "lookup_travel_time", ErrorCode.TOOL_FAILURE, str(exc))
    if (args.origin.strip(), args.destination_reservation_id) != (ref["origin"], ref["destination_reservation_id"]):
        return _failure(TravelTimeOut, args, "lookup_travel_time", ErrorCode.MISSING_INFO,
                        "이 경로의 이동 시간 자료가 없습니다.")
    source = Source(kind=SourceKind.TEST_RESPONSE, ref="contracts.seed.TRAVEL_TEST",
                    evidence="테스트 응답", simulated=True)
    record = ExecutionRecord(tool="lookup_travel_time", input_summary="제주공항 → 제주 식당", actor_id=args.actor_id,
                             ok=True, after={"real_api": False, "travel_minutes": ref["travel_minutes"]},
                             sources=[source])
    demo.log_result(args.actor_id, args.room_id, record)
    return TravelTimeOut(travel_minutes=ref["travel_minutes"], extra_buffer_minutes=ref["extra_buffer_minutes"],
                         source=source, record=record)


def send_card(args: SendCardIn) -> ChatOut:
    try:
        return demo.notify(args.actor_id, args.room_id, args.user_id, args.card_type, args.reservation_id,
                           args.data, args.dedupe_key, tool="send_card")
    except PermissionError:
        return _failure(ChatOut, args, "send_card", ErrorCode.PERMISSION_DENIED, DENIED)
    except RuntimeError as exc:
        return _failure(ChatOut, args, "send_card", ErrorCode.TOOL_FAILURE, str(exc))


def send_message(args: SendMessageIn) -> ChatOut:
    if not args.text.strip():
        return _failure(ChatOut, args, "send_message", ErrorCode.INVALID_INPUT, "메시지를 입력해 주세요.")
    try:
        return demo.notify(args.actor_id, args.room_id, args.user_id, "message", args.reservation_id,
                           {"text": args.text, "sender": "assistant"}, args.dedupe_key, tool="send_message")
    except PermissionError:
        return _failure(ChatOut, args, "send_message", ErrorCode.PERMISSION_DENIED, DENIED)
    except RuntimeError as exc:
        return _failure(ChatOut, args, "send_message", ErrorCode.TOOL_FAILURE, str(exc))


def _kst(dt):
    return clock.to_kst(dt).strftime("%Y-%m-%d %H:%M")


def _test_done(args, tool, summary, message, *, tasks=(), after=None):
    """심사용 테스트 응답. message 에 [심사용 테스트 기능]과 조작 내용을 적고 record 로 실행 내역을 남긴다."""
    text = f"{TAG} {message}"
    record = ExecutionRecord(tool=tool, input_summary=f"{TAG} {summary}", actor_id=args.actor_id, ok=True,
                             after={"test_control": True, "now": clock.now().isoformat(), **(after or {})})
    demo.log_result(args.actor_id, args.room_id, record)
    return TestControlOut(now=clock.now(), actor_id=args.actor_id, message=text, tasks=list(tasks),
                          record=record)


def _test_failure(args, tool, code, message):
    return _failure(TestControlOut, args, tool, code, f"{TAG} {message}")


def _guard(args, tool):
    """권한 검사. 통과하면 None, 실패하면 실패 응답."""
    try:
        demo.check_test_actor(args.actor_id, args.room_id)
    except PermissionError:
        return _test_failure(args, tool, ErrorCode.PERMISSION_DENIED, DENIED)
    return None


def _visible_tasks(actor_id):
    """팀 모드에서만 대기 작업 저장소를 읽는다. 로컬 시연 모드에는 대기 작업이 없다."""
    if demo.store_mode != "team":
        return {}
    out = store_tools.list_wait_tasks(ListWaitTasksIn(actor_id=actor_id))
    return {t.id: t for t in out.tasks} if out.ok else {}


def test_set_clock(args: TestSetClockIn) -> TestControlOut:
    denied = _guard(args, "test_set_clock")
    if denied:
        return denied
    before = _visible_tasks(args.actor_id)
    result = demo.set_clock(args.at)
    after = _visible_tasks(args.actor_id)
    processed = [t for tid, t in after.items()
                 if tid in before and before[tid].status == WaitTaskStatus.PENDING
                 and t.status != WaitTaskStatus.PENDING]
    target = "실제 시각으로 복귀" if args.at is None else f"{_kst(args.at)}(KST)로 변경"
    message = f"테스트 시각을 {target}했습니다. 현재 {_kst(clock.now())}. {result['message']}"
    if processed:
        message += f" 처리된 대기 작업 {len(processed)}건."
    return _test_done(args, "test_set_clock", target, message, tasks=processed,
                      after={"scheduler_ran": result["scheduler_ran"], "processed_task_ids": [t.id for t in processed]})


def test_reset(args: TestResetIn) -> TestControlOut:
    denied = _guard(args, "test_reset")
    if denied:
        return denied
    try:
        ids = demo.reset_scenario(args.actor_id, args.scenario, args.room_id)
    except PermissionError:
        return _test_failure(args, "test_reset", ErrorCode.PERMISSION_DENIED, DENIED)
    except ValueError as exc:
        return _test_failure(args, "test_reset", ErrorCode.INVALID_INPUT, str(exc))
    except RuntimeError as exc:
        return _test_failure(args, "test_reset", ErrorCode.TOOL_FAILURE, str(exc))
    message = (f"초기 상태 {args.scenario}로 되돌렸습니다: {SCENARIO_TEXT[args.scenario]}. "
               f"시각 {_kst(clock.now())}, 대기 작업·알림·처리 이력은 모두 비었습니다. "
               "대기를 다시 등록해야 다음 사례를 시험할 수 있습니다.")
    return _test_done(args, "test_reset", f"초기 상태 {args.scenario}", message,
                      after={"scenario": args.scenario, "reservation_ids": ids})


def test_run_due_tasks(args: Actor) -> TestControlOut:
    denied = _guard(args, "test_run_due_tasks")
    if denied:
        return denied
    if demo.store_mode != "team":
        return _test_done(args, "test_run_due_tasks", "도래한 대기 작업 실행",
                          f"현재 {_kst(clock.now())} 기준 실행할 대기 작업이 없습니다. "
                          "로컬 시연 모드에는 대기 작업 저장소가 없습니다.", after={"task_ids": []})
    try:
        out = store_tools.run_due_wait_tasks(RunDueIn(actor_id=args.actor_id, room_id=args.room_id))
        demo.deliver_wait_outbox()
    except NotImplementedError:
        return _test_failure(args, "test_run_due_tasks", ErrorCode.TOOL_FAILURE, "팀 스케줄러가 아직 연결되지 않았습니다.")
    except Exception:
        return _test_failure(args, "test_run_due_tasks", ErrorCode.TOOL_FAILURE, "대기 작업 실행에 실패했습니다.")
    if not out.ok:
        return _test_failure(args, "test_run_due_tasks", out.error_code or ErrorCode.TOOL_FAILURE,
                             "대기 작업 실행에 실패했습니다.")
    n = len(out.tasks)
    message = (f"현재 {_kst(clock.now())} 기준 도래한 대기 작업 {n}건을 실행했습니다. "
               "같은 시각에 다시 실행해도 같은 알림은 다시 나가지 않습니다."
               if n else f"현재 {_kst(clock.now())} 기준 새로 실행할 대기 작업이 없습니다(이미 처리했거나 아직 때가 아님). "
               "알림은 다시 나가지 않았습니다.")
    return _test_done(args, "test_run_due_tasks", "도래한 대기 작업 실행", message, tasks=out.tasks,
                      after={"task_ids": [t.id for t in out.tasks]})


HANDLERS = {
    "test_set_clock": test_set_clock,
    "test_reset": test_reset,
    "test_run_due_tasks": test_run_due_tasks,
    "inject_mock_event": inject_mock_event,
    "lookup_travel_time": lookup_travel_time,
    "send_card": send_card,
    "send_message": send_message,
}
