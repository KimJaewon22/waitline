"""chat 도구 묶음 (담당: 팀원3). 시그니처는 contracts/tool_specs.py 를 따른다. 구현은 TODO."""
from __future__ import annotations

from contracts.tool_specs import (
    ChatOut,
    MockEventIn,
    ReservationOut,
    SendCardIn,
    SendMessageIn,
    TravelTimeIn,
    TravelTimeOut,
)


def inject_mock_event(args: MockEventIn) -> ReservationOut:
    """모의 예약 이벤트 수신(연동 시뮬레이션, 분류 대기로 저장)  (관련: T05, T06, T17)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("inject_mock_event")


def lookup_travel_time(args: TravelTimeIn) -> TravelTimeOut:
    """이동 시간 조회(고정 테스트 응답, 지정 경로 한정)  (관련: T23, T24)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("lookup_travel_time")


def send_card(args: SendCardIn) -> ChatOut:
    """지정한 방에 카드 전달(중복 키로 재발송 방지)  (관련: T05, T07, T12, T13, T14, T21)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("send_card")


def send_message(args: SendMessageIn) -> ChatOut:
    """지정한 방·사용자에게 질문·알림 전달(중복 키로 재발송 방지)  (관련: T05, T19, T21)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("send_message")


HANDLERS = {
    "inject_mock_event": inject_mock_event,
    "lookup_travel_time": lookup_travel_time,
    "send_card": send_card,
    "send_message": send_message,
}
