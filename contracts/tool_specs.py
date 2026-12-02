"""MCP 도구 계약: 이름·입력·출력 스키마. 구현은 mcp_server/ 각 모듈에서.

규칙
- 모든 입력은 Actor(actor_id 필수)를 상속한다. 권한 검사는 도구 안에서 코드로 한다 (T26).
- 업체 API 로 실제 취소·결제를 호출하는 도구는 만들지 않는다 (T25).
- 중복 방지 키(contracts.dedupe)는 예약·대기 작업·알림 모두에 적용한다.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional, Type

from pydantic import BaseModel, Field, model_validator

from .execution_log import ExecutionRecord
from .models import (ActionKind, ActionRecord, Attendance, AttendanceStatus,
                     Condition, ConditionKind, FeeTier, Notification,
                     Reservation, Source, WaitTask)


class Area(str, Enum):
    EXTRACT = "자료 분석"
    RESERVATION = "예약 관리"
    ATTENDANCE = "참석·조건"
    CALC = "결정 계산"
    WAIT = "대기 작업"
    EXTERNAL = "외부 정보 연결"
    CHAT = "채팅 응답"


class ToolSpec(BaseModel):
    name: str
    area: Area
    description: str
    input_model: Type[BaseModel]
    output_model: Type[BaseModel]
    owner: str  # extract / store / calc / chat
    tests: List[str] = []  # 관련 T번호

    model_config = {"arbitrary_types_allowed": True}


class ErrorCode(str, Enum):
    PERMISSION_DENIED = "permission_denied"  # 예약 내용·근거·존재 여부를 응답에 싣지 않는다 (T26)
    NOT_FOUND = "not_found"
    CONFLICT = "conflict"  # 버전 충돌, 자료 충돌
    INVALID_INPUT = "invalid_input"
    MISSING_INFO = "missing_info"  # 확인이 필요한 정보 부족 (추측 금지)
    TOOL_FAILURE = "tool_failure"  # 저장·외부 도구 오류. 성공으로 표시하지 않는다


class ToolResult(BaseModel):
    """모든 도구 출력의 공통 껍데기."""
    ok: bool = True
    error: Optional[str] = None
    error_code: Optional[ErrorCode] = None
    deduplicated: bool = False  # 같은 dedupe_key 가 이미 처리되어 새로 만들지 않음
    record: Optional[ExecutionRecord] = None


class Actor(BaseModel):
    """모든 도구 입력의 공통 부분.

    actor_id 는 항상 필수다. 권한 검사(조회·수정·이동)는 각 도구가 코드로 하며,
    LLM 이나 채팅 문장에 적힌 이름·예약 id 로 권한이 바뀌지 않는다 (T26).
    에이전트 계층은 actor_id 를 웹 세션의 현재 사용자로만 채운다.
    """
    actor_id: str = Field(min_length=1)
    room_id: Optional[str] = None  # 요청이 들어온 채팅방. None 이면 개인 채팅


# ---------- 자료 분석 (extract) ----------
class ExtractIn(Actor):
    file_path: str


class ExtractOut(ToolResult):
    reservation_draft: Optional[Reservation] = None
    missing_fields: List[str] = []


class ParseEventIn(Actor):
    event_id: str
    payload: Dict[str, Any]


# ---------- 예약 관리 (store) ----------
class SaveReservationIn(Actor):
    reservation: Reservation  # dedupe_key 가 없으면 코드가 contracts.dedupe 로 계산
    expected_version: Optional[int] = None  # 낙관적 락


class CorrectReservationIn(Actor):
    reservation_id: str
    changes: Dict[str, Any]  # 정정할 필드만
    source: Source  # 정정 근거 (예: 사용자 입력). 출처를 기록한다 (T03)
    expected_version: Optional[int] = None


class DuplicateStatus(str, Enum):
    NEW = "new"
    DUPLICATE = "duplicate"  # 동일 내용 → 생성하지 않음
    UPDATE = "update"  # 같은 예약의 유효한 변경 (T17)
    CONFLICT = "conflict"  # 같은 예약 번호인데 내용 충돌, 근거 부족 → 확인 요청 (T04)


class CheckDuplicateIn(Actor):
    reservation: Reservation


class CheckDuplicateOut(ToolResult):
    status: DuplicateStatus = DuplicateStatus.NEW
    existing_reservation_id: Optional[str] = None
    conflicting_fields: List[str] = []


class ReservationIdIn(Actor):
    reservation_id: str


class ReservationOut(ToolResult):
    reservation: Optional[Reservation] = None


class ListReservationsIn(Actor):
    trip_id: Optional[str] = None


class ListReservationsOut(ToolResult):
    reservations: List[Reservation] = []


class MoveLocationIn(Actor):
    reservation_id: str
    to_room_id: Optional[str] = None  # None 이면 개인으로. 분류 대기 예약의 위치 선택에도 사용


class ActionIn(Actor):
    """처리 상태 기록. 업체 API 호출은 없다 (T25)."""
    reservation_id: str
    kind: ActionKind
    evidence: Optional[Source] = None  # CONFIRMATION_EVIDENCE 에서 필수
    note: str = ""
    dedupe_key: Optional[str] = None

    @model_validator(mode="after")
    def _need_evidence(self) -> "ActionIn":
        if self.kind == ActionKind.CONFIRMATION_EVIDENCE and self.evidence is None:
            raise ValueError("확인서 근거 기록에는 evidence 가 필요하다")
        return self


class ActionOut(ToolResult):
    action: Optional[ActionRecord] = None
    management_page_url: Optional[str] = None  # GUIDE_MANAGEMENT_PAGE 일 때 (없으면 None)


# ---------- 참석·조건 (store) ----------
class TripIdIn(Actor):
    trip_id: str


class RecordAttendanceIn(Actor):
    trip_id: str
    user_id: str
    status: AttendanceStatus
    expected_reply_at: Optional[datetime] = None


class AttendanceOut(ToolResult):
    attendances: List[Attendance] = []


class SetConditionIn(Actor):
    trip_id: str
    kind: ConditionKind
    params: Dict[str, Any] = {}


class ConditionOut(ToolResult):
    conditions: List[Condition] = []


class SetBufferIn(Actor):
    """처리 여유 시간(기본 30분) 변경. 실제 마감은 그대로이고 권장 처리 시각만 달라진다 (T15)."""
    buffer_minutes: int = Field(ge=0, le=1440)
    trip_id: Optional[str] = None  # 지정하면 그 여행에만 적용, 없으면 전역 기본값 (하위호환)


class BufferOut(ToolResult):
    buffer_minutes: int = 30
    trip_id: Optional[str] = None  # 적용 범위: None 이면 전역 기본값


# ---------- 결정 계산 (calc) ----------
class LastWaitIn(Actor):
    reservation_id: str


class DecisionDeadline(BaseModel):
    """결정 항목(취소·인원 추가·유지)별 기한. 가장 빠른 기한 하나를 모든 항목에 쓰지 않는다 (T12)."""
    kind: str  # "cancel" | "add_person" | "keep"
    label: str
    status: str
    deadline_at: Optional[datetime] = None  # 실제 마감
    last_wait_at: Optional[datetime] = None  # 권장 처리 시각
    depends_on: List[str] = []
    missing_info: List[str] = []  # 확인할 항목
    reasoning: List[str] = []


class LastWaitOut(ToolResult):
    decisions: List[DecisionDeadline] = []  # 결정 항목별 기한
    last_wait_at: Optional[datetime] = None  # 대표값: 취소 결정의 권장 처리 시각
    deadline_at: Optional[datetime] = None  # 실제 마감
    applied_tier: Optional[FeeTier] = None
    buffer_minutes: int = 30
    reasoning: List[str] = []


class CostOperation(str, Enum):
    CANCEL = "cancel"  # Policy.cancel 구간 사용
    CHANGE = "change"  # Policy.change 구간 사용


class CostIn(Actor):
    reservation_id: str
    at: Optional[datetime] = None  # 기본: clock.now()
    operation: CostOperation = CostOperation.CANCEL


class CostOut(ToolResult):
    fee_krw: int = 0
    refund_krw: Optional[int] = None  # 금액·규정이 없으면 None (0 으로 대체 금지)
    per_person_krw: Optional[int] = None  # 금액·인원이 없으면 None


class DecisionTimeIn(Actor):
    """답변 지연 모델 파라미터. 값은 가정이며 결과에 그대로 돌려준다."""
    reservation_id: str
    late_prob: float = Field(default=0.3, ge=0, le=1)  # 예정 시각을 넘겨 늦게 답할 확률
    decline_prob: float = Field(default=0.3, ge=0, le=1)  # 답한 사람이 불참일 확률
    late_delay_minutes: int = Field(default=1440, ge=0)  # 늦은 답변은 예정 시각보다 이만큼 뒤
    unnecessary_cancel_loss_krw: int = Field(default=0, ge=0)  # 불필요한 취소의 추가 손실


class DecisionTimeCandidate(BaseModel):
    at: datetime
    fee_krw: int
    p_confirmed: float  # 이 시각에 인원 충족이 확정될 확률
    expected_cost_krw: float
    label: str = ""


class DecisionTimeOut(ToolResult):
    """읽기 전용. 추천일 뿐 취소·결제를 하지 않는다. 근거가 부족하면 MISSING_INFO."""
    recommended_at: Optional[datetime] = None
    expected_cost_krw: Optional[float] = None
    candidates: List[DecisionTimeCandidate] = []
    assumptions: dict = {}
    missing_info: List[str] = []
    reasoning: List[str] = []


class OptionKind(str, Enum):
    CANCEL_NOW = "cancel_now"
    CANCEL_AT = "cancel_at"  # at 필요
    KEEP_WITH_HEADCOUNT = "keep_with_headcount"  # headcount 필요


class OptionSpec(BaseModel):
    kind: OptionKind
    at: Optional[datetime] = None
    headcount: Optional[int] = None


class OptionResult(BaseModel):
    option: OptionSpec
    fee_krw: int = 0
    total_krw: Optional[int] = None
    per_person_krw: Optional[int] = None
    note: str = ""


class CompareOptionsIn(Actor):
    reservation_id: str
    options: List[OptionSpec]


class CompareOptionsOut(ToolResult):
    """읽기 전용. 비교로 예약·결제·참석 상태를 바꾸지 않는다 (T14)."""
    results: List[OptionResult] = []


class ImpactOut(ToolResult):
    conditions_met: Optional[bool] = None
    headcount_yes: int = 0
    headcount_pending: int = 0
    affected_reservation_ids: List[str] = []  # 같은 여행의 예약만 (T18)
    recommendation: str = ""  # 코드가 계산한 권고 (근거 포함)


class TravelFeasibilityIn(Actor):
    reservation_id: str  # 도착해야 하는 다음 예약
    origin: str
    arrival_at: datetime  # 출발지 도착 시각


class TravelFeasibilityOut(ToolResult):
    expected_arrival: Optional[datetime] = None
    arrival_deadline: Optional[datetime] = None
    margin_minutes: Optional[int] = None  # 음수면 초과
    feasible: Optional[bool] = None  # 정보 부족이면 None (단정 금지, T24)
    missing_info: List[str] = []
    travel_source: Optional[Source] = None


# ---------- 대기 작업 (store/스케줄러) ----------
class CreateWaitTaskIn(Actor):
    reservation_id: str
    target_user_id: Optional[str] = None
    check_at: datetime
    last_wait_at: Optional[datetime] = None
    dedupe_key: Optional[str] = None  # 없으면 contracts.dedupe.wait_task_key 로 계산


class WaitTaskOut(ToolResult):
    tasks: List[WaitTask] = []


class WaitTaskIdIn(Actor):
    task_id: str


class EndWaitTaskIn(Actor):
    task_id: str
    reason: str  # 종료 이유 기록 (T22)


class ListWaitTasksIn(Actor):
    reservation_id: Optional[str] = None


class RunDueIn(Actor):
    """스케줄러·시연 도구가 호출. 실행 시점에 현재 시각과 상태를 다시 확인한다."""


# ---------- 외부 정보 연결 ----------
class MockEventIn(Actor):
    """모의 예약 이벤트 주입. actor_id 는 이벤트를 받는 사용자 계정."""
    event_id: str  # testdata 이벤트 번호 (예: IMPORT-001). 같은 id 재주입은 중복 처리 (T06)


class TravelTimeIn(Actor):
    origin: str
    destination_reservation_id: str


class TravelTimeOut(ToolResult):
    """고정 테스트 응답. 지정된 출발지·목적지(제주공항 → R03)에만 적용하고
    다른 경로에는 ok=False(MISSING_INFO)로 답한다. 임의 재사용 금지."""
    travel_minutes: Optional[int] = None
    extra_buffer_minutes: int = 0
    source: Optional[Source] = None  # kind=TEST_RESPONSE, evidence "테스트 응답"
    real_api: bool = False  # 실제 API 연결 여부 별도 표시


# ---------- 채팅 응답 (chat) ----------
class SendCardIn(Actor):
    room_id: str
    user_id: Optional[str] = None
    card_type: str  # "last_wait" | "attendance" | "cost" ...
    reservation_id: Optional[str] = None
    data: Dict[str, Any] = {}
    dedupe_key: Optional[str] = None  # 없으면 contracts.dedupe.notification_key 로 계산


class SendMessageIn(Actor):
    room_id: str
    user_id: Optional[str] = None  # None 이면 방 전체
    text: str
    reservation_id: Optional[str] = None
    dedupe_key: Optional[str] = None


class ChatOut(ToolResult):
    delivered: bool = False
    notification: Optional[Notification] = None


def _t(name: str, area: Area, desc: str, i: Type[BaseModel], o: Type[BaseModel],
       owner: str, tests: str) -> ToolSpec:
    return ToolSpec(name=name, area=area, description=desc, input_model=i,
                    output_model=o, owner=owner, tests=tests.split())


TOOL_SPECS: List[ToolSpec] = [
    # 자료 분석
    _t("extract_reservation", Area.EXTRACT, "이미지/PDF/텍스트에서 예약 초안과 근거 추출", ExtractIn, ExtractOut, "extract", "T01 T02 T03 T04 T17"),
    _t("parse_event", Area.EXTRACT, "예약 이벤트·변경 통지를 예약 초안으로 해석", ParseEventIn, ExtractOut, "extract", "T05 T06 T17"),
    # 예약 관리
    _t("check_duplicate", Area.RESERVATION, "예약 초안의 중복·변경·충돌 판정", CheckDuplicateIn, CheckDuplicateOut, "store", "T04 T06 T17"),
    _t("save_reservation", Area.RESERVATION, "예약 저장(권한·버전·중복 키 검사)", SaveReservationIn, ReservationOut, "store", "T01 T02 T04 T06 T17 T27"),
    _t("correct_reservation", Area.RESERVATION, "예약 정정(근거 출처 기록)", CorrectReservationIn, ReservationOut, "store", "T03 T04 T16"),
    _t("get_reservation", Area.RESERVATION, "예약 1건 조회(권한 검사)", ReservationIdIn, ReservationOut, "store", "T01 T09 T10 T26"),
    _t("list_reservations", Area.RESERVATION, "접근 가능한 예약 목록(권한 검사)", ListReservationsIn, ListReservationsOut, "store", "T08 T09 T10 T26"),
    _t("move_reservation", Area.RESERVATION, "예약 관리 위치 이동(권한 검사, 분류 대기 포함)", MoveLocationIn, ReservationOut, "store", "T05 T06 T07 T26 T27"),
    _t("record_reservation_action", Area.RESERVATION, "관리 페이지 안내·취소 의사·완료 보고·확인서 근거 기록(업체 호출 없음)", ActionIn, ActionOut, "store", "T25"),
    # 참석·조건
    _t("record_attendance", Area.ATTENDANCE, "참석 응답·답변 예정 시각 기록", RecordAttendanceIn, AttendanceOut, "store", "T11 T12 T20"),
    _t("get_attendance", Area.ATTENDANCE, "여행별 참석 현황 조회", TripIdIn, AttendanceOut, "store", "T11 T12 T13 T20"),
    _t("set_condition", Area.ATTENDANCE, "여행 진행 조건 설정", SetConditionIn, ConditionOut, "store", "T13"),
    _t("set_buffer_minutes", Area.ATTENDANCE, "처리 여유 시간 변경(기본 30분, trip_id로 여행별 설정, 실제 마감은 불변)", SetBufferIn, BufferOut, "store", "T15"),
    _t("get_conditions", Area.ATTENDANCE, "여행별 진행 조건 조회", TripIdIn, ConditionOut, "store", "T12 T13"),
    # 결정 계산
    _t("calc_last_wait", Area.CALC, "결정 항목별 실제 마감·권장 처리 시각 계산", LastWaitIn, LastWaitOut, "calc", "T12 T13 T15 T16 T17"),
    _t("calc_cost", Area.CALC, "특정 시점의 취소·변경 비용 계산", CostIn, CostOut, "calc", "T14 T15"),
    _t("compare_options", Area.CALC, "선택지별 비용 비교(읽기 전용)", CompareOptionsIn, CompareOptionsOut, "calc", "T14"),
    _t("calc_impact", Area.CALC, "참석·조건 변경이 같은 여행 예약에 주는 영향 계산", ReservationIdIn, ImpactOut, "calc", "T11 T12 T13 T18"),
    _t("recommend_decision_time", Area.CALC, "취소 수수료 구간·답변 지연 확률 기반 최적 결정 시점 추천", DecisionTimeIn, DecisionTimeOut, "calc", "T12 T15"),
    _t("calc_travel_feasibility", Area.CALC, "이동 시간 기반 도착 가능성 계산", TravelFeasibilityIn, TravelFeasibilityOut, "calc", "T23 T24"),
    # 대기 작업
    _t("create_wait_task", Area.WAIT, "대기 작업 등록(중복 키로 재전달 방지)", CreateWaitTaskIn, WaitTaskOut, "store", "T19 T20 T21"),
    _t("list_wait_tasks", Area.WAIT, "대기 작업 목록", ListWaitTasksIn, WaitTaskOut, "store", "T19 T22"),
    _t("run_due_wait_tasks", Area.WAIT, "실행 시점 도래 작업 확인·실행(현재 시각·상태 재확인)", RunDueIn, WaitTaskOut, "store", "T19 T20 T21"),
    _t("end_wait_task", Area.WAIT, "대기 작업 종료(이유 기록)", EndWaitTaskIn, WaitTaskOut, "store", "T20 T22"),
    _t("retry_wait_task", Area.WAIT, "실패한 대기 작업 재시도", WaitTaskIdIn, WaitTaskOut, "store", "T21 T27"),
    # 외부 정보 연결
    _t("inject_mock_event", Area.EXTERNAL, "모의 예약 이벤트 수신(연동 시뮬레이션, 분류 대기로 저장)", MockEventIn, ReservationOut, "chat", "T05 T06 T17"),
    _t("lookup_travel_time", Area.EXTERNAL, "이동 시간 조회(고정 테스트 응답, 지정 경로 한정)", TravelTimeIn, TravelTimeOut, "chat", "T23 T24"),
    # 채팅 응답
    _t("send_card", Area.CHAT, "지정한 방에 카드 전달(중복 키로 재발송 방지)", SendCardIn, ChatOut, "chat", "T05 T07 T12 T13 T14 T21"),
    _t("send_message", Area.CHAT, "지정한 방·사용자에게 질문·알림 전달(중복 키로 재발송 방지)", SendMessageIn, ChatOut, "chat", "T05 T19 T21"),
]

TOOLS_BY_NAME: Dict[str, ToolSpec] = {t.name: t for t in TOOL_SPECS}
