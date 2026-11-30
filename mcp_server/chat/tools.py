"""MCP handlers used by the local chat demonstration."""
from __future__ import annotations

from contracts import seed
from contracts.execution_log import ExecutionRecord
from contracts.models import Source, SourceKind
from contracts.tool_specs import (
    ChatOut, ErrorCode, MockEventIn, ReservationOut, SendCardIn, SendMessageIn,
    TravelTimeIn, TravelTimeOut,
)
from .service import DENIED, demo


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


HANDLERS = {
    "inject_mock_event": inject_mock_event,
    "lookup_travel_time": lookup_travel_time,
    "send_card": send_card,
    "send_message": send_message,
}
