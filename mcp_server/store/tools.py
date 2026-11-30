"""store 도구 묶음 (담당: 팀원2). 시그니처는 contracts/tool_specs.py 를 따른다. 구현은 TODO."""
from __future__ import annotations

from contracts.tool_specs import (
    ActionIn,
    ActionOut,
    AttendanceOut,
    CheckDuplicateIn,
    CheckDuplicateOut,
    ConditionOut,
    CorrectReservationIn,
    CreateWaitTaskIn,
    EndWaitTaskIn,
    ListReservationsIn,
    ListReservationsOut,
    ListWaitTasksIn,
    MoveLocationIn,
    RecordAttendanceIn,
    ReservationIdIn,
    ReservationOut,
    RunDueIn,
    SaveReservationIn,
    SetConditionIn,
    TripIdIn,
    WaitTaskIdIn,
    WaitTaskOut,
)


def check_duplicate(args: CheckDuplicateIn) -> CheckDuplicateOut:
    """예약 초안의 중복·변경·충돌 판정  (관련: T04, T06, T17)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("check_duplicate")


def save_reservation(args: SaveReservationIn) -> ReservationOut:
    """예약 저장(권한·버전·중복 키 검사)  (관련: T01, T02, T04, T06, T17, T27)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("save_reservation")


def correct_reservation(args: CorrectReservationIn) -> ReservationOut:
    """예약 정정(근거 출처 기록)  (관련: T03, T04, T16)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("correct_reservation")


def get_reservation(args: ReservationIdIn) -> ReservationOut:
    """예약 1건 조회(권한 검사)  (관련: T01, T09, T10, T26)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("get_reservation")


def list_reservations(args: ListReservationsIn) -> ListReservationsOut:
    """접근 가능한 예약 목록(권한 검사)  (관련: T08, T09, T10, T26)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("list_reservations")


def move_reservation(args: MoveLocationIn) -> ReservationOut:
    """예약 관리 위치 이동(권한 검사, 분류 대기 포함)  (관련: T05, T06, T07, T26, T27)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("move_reservation")


def record_reservation_action(args: ActionIn) -> ActionOut:
    """관리 페이지 안내·취소 의사·완료 보고·확인서 근거 기록(업체 호출 없음)  (관련: T25)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("record_reservation_action")


def record_attendance(args: RecordAttendanceIn) -> AttendanceOut:
    """참석 응답·답변 예정 시각 기록  (관련: T11, T12, T20)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("record_attendance")


def get_attendance(args: TripIdIn) -> AttendanceOut:
    """여행별 참석 현황 조회  (관련: T11, T12, T13, T20)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("get_attendance")


def set_condition(args: SetConditionIn) -> ConditionOut:
    """여행 진행 조건 설정  (관련: T13)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("set_condition")


def get_conditions(args: TripIdIn) -> ConditionOut:
    """여행별 진행 조건 조회  (관련: T12, T13)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("get_conditions")


def create_wait_task(args: CreateWaitTaskIn) -> WaitTaskOut:
    """대기 작업 등록(중복 키로 재전달 방지)  (관련: T19, T20, T21)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("create_wait_task")


def list_wait_tasks(args: ListWaitTasksIn) -> WaitTaskOut:
    """대기 작업 목록  (관련: T19, T22)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("list_wait_tasks")


def run_due_wait_tasks(args: RunDueIn) -> WaitTaskOut:
    """실행 시점 도래 작업 확인·실행(현재 시각·상태 재확인)  (관련: T19, T20, T21)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("run_due_wait_tasks")


def end_wait_task(args: EndWaitTaskIn) -> WaitTaskOut:
    """대기 작업 종료(이유 기록)  (관련: T20, T22)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("end_wait_task")


def retry_wait_task(args: WaitTaskIdIn) -> WaitTaskOut:
    """실패한 대기 작업 재시도  (관련: T21, T27)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("retry_wait_task")


HANDLERS = {
    "check_duplicate": check_duplicate,
    "save_reservation": save_reservation,
    "correct_reservation": correct_reservation,
    "get_reservation": get_reservation,
    "list_reservations": list_reservations,
    "move_reservation": move_reservation,
    "record_reservation_action": record_reservation_action,
    "record_attendance": record_attendance,
    "get_attendance": get_attendance,
    "set_condition": set_condition,
    "get_conditions": get_conditions,
    "create_wait_task": create_wait_task,
    "list_wait_tasks": list_wait_tasks,
    "run_due_wait_tasks": run_due_wait_tasks,
    "end_wait_task": end_wait_task,
    "retry_wait_task": retry_wait_task,
}
