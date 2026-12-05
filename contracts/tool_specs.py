"""MCP 도구 계약: 이름·입력·출력 스키마. 구현은 mcp_server/ 각 모듈에서.

규칙
- 모든 입력은 Actor(actor_id 필수)를 상속한다. 권한 검사는 도구 안에서 코드로 한다 (T26).
- 업체 API 로 실제 취소·결제를 호출하는 도구는 만들지 않는다 (T25).
- 중복 방지 키(contracts.dedupe)는 예약·대기 작업·알림 모두에 적용한다.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Literal, Optional, Type

from pydantic import BaseModel, Field, model_validator

from .execution_log import ExecutionRecord
from .models import (ActionKind, ActionRecord, Attendance, AttendanceStatus,
                     Condition, ConditionKind, FeeTier, Notification,
                     Reservation, Room, Source, User, WaitTask)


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
    exposed: bool = True  # False 면 빌더(MCP tools/list)에 등록하지 않아 호출도 못 한다. 로컬 테스트의 직접 호출에는 영향 없음
    # tools/list 의 title·annotations. 힌트일 뿐 권한 검사·동의 절차를 대체하지 않는다 (검사는 핸들러가 한다)
    title: str = ""
    read_only: Optional[bool] = None  # 상태를 바꾸지 않으면 True (조회·검색·계산)
    destructive: bool = False  # 삭제하거나 다른 사람에게 정보를 공개하면 True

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
    빌더 배포에서는 웹 세션이 없으므로 서버가 BUILDER_ACTOR_ID 로 덮어쓴다 (임시 결정, R1 진단 후 확정).
    """
    actor_id: str = Field(min_length=1)
    room_id: Optional[str] = None  # 요청이 들어온 채팅방. None 이면 개인 채팅


# ---------- 자료 분석 (extract) ----------
class ExtractIn(Actor):
    """확인서 판독 입력. file_path 와 text 중 정확히 하나만 준다.

    text 는 채팅에 붙여 넣은 확인서 글이거나, 빌더 모델이 이미지에서 옮긴 글이다 (text_origin 으로 구분).
    model_transcription 으로 얻은 기한·금액은 사용자 확인 전에는 저장하지 않는다 (ExtractOut.needs_confirmation).
    """
    file_path: Optional[str] = None
    text: Optional[str] = None
    text_origin: Literal["user_text", "model_transcription"] = "user_text"
    conversation_id: Optional[str] = None  # 같은 대화의 초안끼리만 묶기 위한 ID

    @model_validator(mode="after")
    def _one_input(self) -> "ExtractIn":
        if (self.file_path is None) == (self.text is None):
            raise ValueError("file_path 와 text 중 정확히 하나만 보내야 한다")
        return self


class ExtractOut(ToolResult):
    reservation_draft: Optional[Reservation] = None
    missing_fields: List[str] = []
    draft_id: Optional[str] = None  # 누락이 있어도 초안을 보관하고 ID 를 돌려준다 (4.1(3))
    needs_confirmation: List[str] = []  # 모델 판독 값 중 사용자 확인이 필요한 항목 (기한·금액)


class ParseEventIn(Actor):
    event_id: str
    payload: Dict[str, Any]


# ---------- 예약 관리 (store) ----------
class SaveReservationIn(Actor):
    reservation: Optional[Reservation] = None  # dedupe_key 가 없으면 코드가 contracts.dedupe 로 계산
    draft_id: Optional[str] = None  # 보관된 초안으로 저장. ready_to_save 가 아니면 MISSING_INFO
    expected_version: Optional[int] = None  # 낙관적 락

    @model_validator(mode="after")
    def _one_source(self) -> "SaveReservationIn":
        if (self.reservation is None) == (self.draft_id is None):
            raise ValueError("reservation 과 draft_id 중 정확히 하나만 보내야 한다")
        return self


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
    message: str = ""  # 사용자에게 보일 안내. 심사용 테스트 도구는 "[심사용 테스트 기능]"으로 시작한다


class ListReservationsIn(Actor):
    trip_id: Optional[str] = None


class ListReservationsOut(ToolResult):
    reservations: List[Reservation] = []


class MoveLocationIn(Actor):
    reservation_id: str
    to_room_id: Optional[str] = None  # None 이면 개인으로. 분류 대기 예약의 위치 선택에도 사용
    trip_id: Optional[str] = None  # 방에 여행이 여러 개일 때 사용자가 고른 여행. 그 방의 여행이어야 한다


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
    kind: str  # "cancel" | "add_person" | "reduce_person" | "keep"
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
    REDUCE_HEADCOUNT = "reduce_headcount"  # headcount(줄인 뒤 인원), at 필요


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


class ImpactDecision(BaseModel):
    """같은 여행 예약의 결정 하나. 권장 시각이 빠른 순으로 나열해 '무엇부터 정할지'를 보여 준다 (5.1.3)."""
    reservation_id: str
    name: str
    kind: str  # DecisionDeadline.kind
    label: str = ""
    last_wait_at: Optional[datetime] = None
    deadline_at: Optional[datetime] = None


class ImpactOut(ToolResult):
    conditions_met: Optional[bool] = None
    headcount_yes: int = 0
    headcount_pending: int = 0
    affected_reservation_ids: List[str] = []  # 같은 여행의 예약만 (T18)
    ordered_decisions: List[ImpactDecision] = []  # 권장 시각 순 (권장 시각 없는 결정은 뒤)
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


# ---------- 빌더용 추가: 컨텍스트·초안·심사용 테스트 ----------
class TripSummary(BaseModel):
    trip_id: str
    room_id: Optional[str] = None
    reservation_ids: List[str] = []
    reservation_names: List[str] = []


class ContextOut(ToolResult):
    """대화 시작 때 부른다. LLM 은 현재 시각·사용자·방을 스스로 알 수 없다."""
    now: Optional[datetime] = None
    is_test_clock: bool = False  # True 면 심사용 테스트 시각
    actor: Optional[User] = None
    room: Optional[Room] = None
    rooms: List[Room] = []  # actor 가 접근 가능한 방
    trips: List[TripSummary] = []


class ListRoomMembersIn(Actor):
    room_id: str  # Actor.room_id 와 같은 이름. 필수로 다시 선언한다
    name_query: Optional[str] = None  # "민수" 같은 이름 일부


class MembersOut(ToolResult):
    members: List[User] = []


class SearchReservationsIn(Actor):
    query: str


class DraftSummary(BaseModel):
    draft_id: str
    name: str
    missing_fields: List[str] = []
    created_at: datetime


class CompleteDraftIn(Actor):
    draft_id: str
    answers: Dict[str, Any]  # 필드명 → 값 (예: {"policy.cancel.free_deadline": "2026-12-10T18:00:00+09:00"}). 키 규칙은 mcp_server/store/drafts.py 상단 참고
    evidence: str  # 사용자 답변 원문. 출처는 SourceKind.USER_ANSWER 로 기록한다
    confirm_fields: List[str] = []  # 사용자가 확인한 모델 판독 항목
    conversation_id: Optional[str] = None


class DraftIdIn(Actor):
    draft_id: str


class DiscardDraftIn(DraftIdIn):
    reason: str = ""


class ListDraftsIn(Actor):
    conversation_id: Optional[str] = None


class DraftOut(ToolResult):
    draft_id: Optional[str] = None
    reservation_draft: Optional[Reservation] = None
    missing_fields: List[str] = []
    needs_confirmation: List[str] = []
    ready_to_save: bool = False  # missing_fields·needs_confirmation 이 모두 비었을 때만 True


class DraftListOut(ToolResult):
    drafts: List[DraftSummary] = []


class TestSetClockIn(Actor):
    at: Optional[datetime] = None  # None 이면 실제 시각으로 되돌린다


class TestResetIn(Actor):
    scenario: Literal["4.1", "5.x", "5.1.3"]  # 4.1: R01 없는 4건 / 5.x: R01 있는 5건 / 5.1.3: 5건 + 같은 방의 다른 여행 예약 R07


class TestControlOut(ToolResult):
    """[심사용 테스트 기능] 응답. 실제 서비스 기능과 섞이지 않게 message 에 조작 내용을 적는다."""
    now: Optional[datetime] = None
    actor_id: Optional[str] = None
    message: str = ""
    tasks: List[WaitTask] = []


def _t(name: str, area: Area, desc: str, i: Type[BaseModel], o: Type[BaseModel],
       owner: str, tests: str, exposed: bool = True) -> ToolSpec:
    return ToolSpec(name=name, area=area, description=desc, input_model=i,
                    output_model=o, owner=owner, tests=tests.split(), exposed=exposed)


TOOL_SPECS: List[ToolSpec] = [
    # 자료 분석
    _t("extract_reservation", Area.EXTRACT, "예약 확인서(PDF 파일 경로 또는 글)에서 날짜·인원·금액·취소/인원 추가 규정을 읽어 초안을 만든다. 확인서를 붙여 넣거나 올렸을 때 쓴다. 이미지는 보이는 글자를 그대로 옮겨 text 로 넘기고 text_origin='model_transcription' 을 준다. draft_id·빠진 항목(missing_fields)·확인할 항목(needs_confirmation)을 돌려준다. 저장은 하지 않으며, 빠진 항목이 없어도 저장은 사용자가 시킬 때 save_reservation 으로 한다.", ExtractIn, ExtractOut, "extract", "T01 T02 T03 T04 T17"),
    _t("parse_event", Area.EXTRACT, "예약 이벤트·변경 통지를 예약 초안으로 해석", ParseEventIn, ExtractOut, "extract", "T05 T06 T17", exposed=False),
    # 예약 관리
    _t("check_duplicate", Area.RESERVATION, "예약 초안의 중복·변경·충돌 판정", CheckDuplicateIn, CheckDuplicateOut, "store", "T04 T06 T17", exposed=False),
    _t("save_reservation", Area.RESERVATION, "예약을 처음 저장한다. 초안은 draft_id 로 저장한다(빠진 항목이 남아 있으면 MISSING_INFO). 같은 예약은 다시 만들지 않고, 같은 예약 번호인데 금액·규정이 다르면 덮어쓰지 않고 CONFLICT 를 돌려준다. 사용자가 저장을 시켰을 때만 쓴다. 초안 보완·판독값 확인·ready_to_save 만으로는 부르지 않는다.", SaveReservationIn, ReservationOut, "store", "T01 T02 T04 T06 T17 T27"),
    _t("correct_reservation", Area.RESERVATION, "이미 저장된 예약의 값을 고친다. 사용자가 금액·기한 등을 바로잡아 줄 때 쓰고, source 에 출처(사용자 답변이면 kind='user_answer', evidence=사용자 원문)를 남긴다. 저장 전 초안은 complete_draft 를 쓴다.", CorrectReservationIn, ReservationOut, "store", "T03 T04 T16"),
    _t("get_reservation", Area.RESERVATION, "예약 1건의 상세(날짜·인원·금액·규정·관리 위치·근거)를 돌려준다. 예약 id 를 알 때 쓴다. 이름만 알면 search_reservations 로 id 를 찾을 수 있다. 권한이 없으면 거절된다.", ReservationIdIn, ReservationOut, "store", "T01 T09 T10 T26"),
    _t("list_reservations", Area.RESERVATION, "현재 사용자가 볼 수 있는 예약 목록을 돌려준다. room_id 를 비우면 개인 예약과 사용자가 속한 모든 방의 예약('전체 예약'), room_id 를 주면 그 방의 예약만. trip_id 로 한 여행만 볼 수도 있다.", ListReservationsIn, ListReservationsOut, "store", "T08 T09 T10 T26"),
    _t("move_reservation", Area.RESERVATION, "예약의 관리 위치를 바꾼다(개인 ↔ 방, 분류 대기 → 방). 예약을 복사하지 않아 예약 번호·이력이 유지된다. 옮기면 그 방 구성원 모두가 보게 되므로 사용자가 옮기라고 했을 때만 쓰고, 공개 대상을 함께 알린다.", MoveLocationIn, ReservationOut, "store", "T05 T06 T07 T26 T27"),
    _t("record_reservation_action", Area.RESERVATION, "예약 처리 상황을 기록만 한다: 관리 페이지 안내(guide_management_page), 취소 의사(cancel_intent), 사용자 완료 보고(user_reported_done), 확인서 근거(confirmation_evidence). 업체에 실제로 취소·결제하지 않는다.", ActionIn, ActionOut, "store", "T25"),
    # 참석·조건
    _t("record_attendance", Area.ATTENDANCE, "여행 참석 상태(yes·no·pending)와 답변 예정 시각을 기록한다. '민수 답이 내일 11시로 늦어졌어'는 status='pending' 을 유지하고 expected_reply_at 만 바꾼다. 답변 예정 시각이 지나도 불참으로 바꾸지 않는다. 기록 뒤 영향은 calc_impact 로 계산할 수 있다.", RecordAttendanceIn, AttendanceOut, "store", "T11 T12 T20"),
    _t("get_attendance", Area.ATTENDANCE, "여행의 참석 현황(확정·미정·불참과 각자의 답변 예정 시각)을 돌려준다. '누가 아직 답 안 했어?'에 쓴다.", TripIdIn, AttendanceOut, "store", "T11 T12 T13 T20"),
    _t("set_condition", Area.ATTENDANCE, "여행 진행 조건을 기록한다: 최소 인원(min_headcount), 필수 참석자(required_person, 예: '민수가 못 가면 안 가'). 사용자가 조건을 말했을 때만 쓴다. 조건 변경의 영향은 calc_impact 로 계산할 수 있다.", SetConditionIn, ConditionOut, "store", "T13"),
    _t("set_buffer_minutes", Area.ATTENDANCE, "처리 여유 시간 변경(기본 30분, trip_id로 여행별 설정, 실제 마감은 불변)", SetBufferIn, BufferOut, "store", "T15", exposed=False),
    _t("get_conditions", Area.ATTENDANCE, "여행에 걸린 진행 조건(최소 인원·필수 참석자)을 돌려준다. '체험 몇 명이어야 해?'처럼 조건을 물을 때 쓴다.", TripIdIn, ConditionOut, "store", "T12 T13"),
    # 결정 계산
    _t("calc_last_wait", Area.CALC, "예약 1건의 결정 항목(무료 취소·인원 추가·인원 감소·유지)별 실제 마감, 권장 처리 시각(마감 - 처리 여유 30분), 판정(기다려도 됨/오늘 정해야 함/마감 등)과 근거를 돌려준다. '언제까지 기다려도 돼?', '마감이 언제야?'에 쓴다. 비용 비교는 compare_options.", LastWaitIn, LastWaitOut, "calc", "T12 T13 T15 T16 T17"),
    _t("calc_cost", Area.CALC, "한 시점(at)에 취소·변경하면 드는 비용 하나를 돌려준다. '지금 취소하면 얼마야?'처럼 시점이 하나일 때 쓴다. 여러 선택지를 비교할 때는 compare_options.", CostIn, CostOut, "calc", "T14 T15"),
    _t("compare_options", Area.CALC, "여러 선택지의 비용을 한 번에 비교한다: 지금 취소(cancel_now), 특정 시각 취소(cancel_at+at), 인원별 진행(keep_with_headcount+headcount), 인원 감소(reduce_headcount). 총액과 1인 분담액을 돌려준다. 읽기 전용이라 예약은 바뀌지 않는다.", CompareOptionsIn, CompareOptionsOut, "calc", "T14"),
    _t("calc_impact", Area.CALC, "참석·조건 변화가 같은 여행의 모든 예약에 주는 영향을 돌려준다. ordered_decisions 는 결정할 일을 권장 시각이 빠른 순서로 정렬한 목록이다. '뭐부터 정해야 해?', 답변 시각이 바뀐 뒤 재검토에 쓴다. 다른 여행 예약은 건드리지 않는다.", ReservationIdIn, ImpactOut, "calc", "T11 T12 T13 T18"),
    _t("recommend_decision_time", Area.CALC, "취소 수수료 구간·답변 지연 확률 기반 최적 결정 시점 추천", DecisionTimeIn, DecisionTimeOut, "calc", "T12 T15", exposed=False),
    _t("calc_travel_feasibility", Area.CALC, "출발지(origin)와 도착 시각(arrival_at)으로 다음 예약(식당 등)에 허용 시각 안에 도착할 수 있는지 판단한다. 이동 시간은 제출 버전에서 테스트용 고정값이다. 바뀌기 전·후를 비교하려면 두 번 부른다.", TravelFeasibilityIn, TravelFeasibilityOut, "calc", "T23 T24"),
    # 대기 작업
    _t("create_wait_task", Area.WAIT, "'17시까지 민수 답을 기다려 줘' 같은 대기 작업을 저장한다(대상 예약·응답자·확인 시각). 답이 오면 다시 계산하고 끝나며, 확인 시각까지 답이 없으면 그 방에 남은 결정을 알린다. 같은 요청을 다시 받아도 하나로 합친다. 사용자가 기다리라고 했을 때만 쓴다.", CreateWaitTaskIn, WaitTaskOut, "store", "T19 T20 T21"),
    _t("list_wait_tasks", Area.WAIT, "등록된 대기 작업 목록(상태·확인 시각·응답 대상)을 돌려준다. '기다리는 거 보여줘'나 대기를 끝내기 전에 쓴다.", ListWaitTasksIn, WaitTaskOut, "store", "T19 T22"),
    _t("run_due_wait_tasks", Area.WAIT, "실행 시점 도래 작업 확인·실행(현재 시각·상태 재확인)", RunDueIn, WaitTaskOut, "store", "T19 T20 T21", exposed=False),
    _t("end_wait_task", Area.WAIT, "대기 작업을 끝낸다(이유 기록). 사용자가 기다리는 걸 그만두라고 했을 때만 쓴다.", EndWaitTaskIn, WaitTaskOut, "store", "T20 T22"),
    _t("retry_wait_task", Area.WAIT, "실패한 대기 작업 재시도", WaitTaskIdIn, WaitTaskOut, "store", "T21 T27", exposed=False),
    # 외부 정보 연결
    _t("inject_mock_event", Area.EXTERNAL, "모의 예약 이벤트 수신(연동 시뮬레이션, 분류 대기로 저장)", MockEventIn, ReservationOut, "chat", "T05 T06 T17", exposed=False),
    _t("lookup_travel_time", Area.EXTERNAL, "이동 시간 조회(고정 테스트 응답, 지정 경로 한정)", TravelTimeIn, TravelTimeOut, "chat", "T23 T24", exposed=False),
    # 채팅 응답
    _t("send_card", Area.CHAT, "방에 예약 카드(기한·비용 요약)를 보낸다. 같은 카드는 다시 보내지 않는다. 사용자가 방에 공유해 달라고 했을 때만 쓴다. 카카오톡 발송이 아니라 서비스 안의 방 메시지다.", SendCardIn, ChatOut, "chat", "T05 T07 T12 T13 T14 T21"),
    _t("send_message", Area.CHAT, "방 또는 방 구성원에게 질문·알림 글을 보낸다(예: 민수에게 답을 앞당겨 달라고 요청). 같은 내용은 다시 보내지 않는다. 사용자가 보내 달라고 했을 때만 쓴다. 카카오톡 발송이 아니라 서비스 안의 방 메시지다.", SendMessageIn, ChatOut, "chat", "T05 T19 T21"),
    # 빌더용 추가: 컨텍스트·검색·초안
    _t("get_context", Area.CHAT, "현재 시각(now, 테스트 시각이면 is_test_clock=참)·사용자·볼 수 있는 방·방별 여행과 예약 목록을 반환한다. 상대 날짜('오늘·내일') 해석이나 방·예약 확인에 사용한다. 사용자는 서버가 정해 응답의 actor 로 돌려주므로 actor_id 에는 자리표시 값을 넣어도 된다.", Actor, ContextOut, "chat", "T26"),
    _t("list_room_members", Area.CHAT, "방 구성원 목록을 돌려준다. name_query 로 사람 이름('민수')을 사용자 id 로 바꿀 때 쓴다. 그 방 구성원만 조회할 수 있다.", ListRoomMembersIn, MembersOut, "chat", "T26"),
    _t("search_reservations", Area.RESERVATION, "예약 이름으로 볼 수 있는 예약을 찾는다(예: '제주 숙소'). 같은 이름이 여럿이면 날짜·업체로 구분할 수 있게 후보를 모두 돌려준다. id 를 모를 때 쓴다.", SearchReservationsIn, ListReservationsOut, "store", "T10 T26"),
    _t("complete_draft", Area.RESERVATION, "보관 중인 초안의 빠진 항목을 사용자 답으로 채운다(출처: 사용자 답변). 무료 취소 기한은 answers 키 'policy.cancel.free_deadline'. 이미 확인한 판독값은 confirm_fields 로 기록한다. ready_to_save 가 참이어도 '저장할 수 있다'는 뜻일 뿐 저장 동의가 아니다. 저장은 사용자가 그 초안의 저장을 시킬 때만 save_reservation(draft_id) 로 한다. 이미 저장된 예약을 고칠 때는 correct_reservation 을 쓴다.", CompleteDraftIn, DraftOut, "store", "T03"),
    _t("list_drafts", Area.RESERVATION, "현재 사용자가 보완 중인 예약 초안 목록(draft_id·예약명·빠진 항목)을 돌려준다. 사용자의 말이 앞선 질문에 대한 답처럼 보일 때(예: '18시 전까지야') 어느 초안의 답인지 찾는 데 쓴다.", ListDraftsIn, DraftListOut, "store", "T03"),
    _t("discard_draft", Area.RESERVATION, "보관 중인 예약 초안을 버린다. 사용자가 잘못 읽힌 초안을 버려 달라고 할 때만 쓴다. 저장된 예약은 지우지 않는다.", DiscardDraftIn, DraftOut, "store", "T03"),
    # 심사용 테스트 도구: 배포 서버에는 등록하지 않는다(exposed=False). 로컬 테스트의 핸들러 직접 호출에만 쓴다.
    _t("test_set_clock", Area.EXTERNAL, "[심사용 테스트 기능] 테스트 시각을 바꾸고(at 을 비우면 실제 시각으로 복귀) 실행 시점이 된 대기 작업을 확인한다. 사용자가 시각 변경을 분명히 요청할 때만 쓴다.", TestSetClockIn, TestControlOut, "chat", "T19 T20", exposed=False),
    _t("test_reset", Area.EXTERNAL, "[심사용 테스트 기능] 시나리오 초기 상태로 되돌린다(4.1: 예약 4건, 5.x: 예약 5건, 5.1.3: 예약 6건). 등록한 예약·대기 작업이 모두 지워지므로 사용자가 초기화를 분명히 요청할 때만 쓴다.", TestResetIn, TestControlOut, "chat", "T19", exposed=False),
    _t("test_run_due_tasks", Area.EXTERNAL, "[심사용 테스트 기능] 실행 시점이 된 대기 작업을 지금 실행한다(같은 시각에 두 번 실행해도 알림은 한 번). 사용자가 요청할 때만 쓴다.", Actor, TestControlOut, "chat", "T19 T21", exposed=False),
    _t("test_inject_event", Area.EXTERNAL, "[심사용 테스트 기능] 외부 서비스에서 예약이 들어온 상황(연동 시뮬레이션)을 만든다. 예약은 '분류 대기'로 저장돼 본인에게만 보인다. 사용자가 요청할 때만 쓴다.", MockEventIn, ReservationOut, "chat", "T05 T06 T17", exposed=False),
]

# tools/list 의 title·annotations (핸들러가 실제로 하는 일 기준).
# 이름: (title, readOnlyHint, destructiveHint)
#  - extract_reservation 은 초안을 보관소에 저장하므로 읽기 전용이 아니다.
#  - move_reservation·send_card·send_message 는 방 구성원에게 예약·메시지를 공개하므로 destructive.
#  - discard_draft 는 초안을 삭제하므로 destructive. end_wait_task 는 상태·이력을 남기는 종료라 삭제가 아니다.
_ANNOTATIONS: Dict[str, tuple] = {
    "extract_reservation": ("예약 확인서 읽기(초안 보관)", False, False),
    "save_reservation": ("예약 저장", False, False),
    "correct_reservation": ("예약 정정", False, False),
    "get_reservation": ("예약 상세 조회", True, False),
    "list_reservations": ("예약 목록 조회", True, False),
    "move_reservation": ("예약 관리 위치 이동", False, True),
    "record_reservation_action": ("예약 처리 상황 기록", False, False),
    "record_attendance": ("참석 응답 기록", False, False),
    "get_attendance": ("참석 현황 조회", True, False),
    "set_condition": ("진행 조건 설정", False, False),
    "get_conditions": ("진행 조건 조회", True, False),
    "calc_last_wait": ("결정 기한 계산", True, False),
    "calc_cost": ("취소·변경 비용 계산", True, False),
    "compare_options": ("선택지 비용 비교", True, False),
    "calc_impact": ("참석·조건 영향 계산", True, False),
    "calc_travel_feasibility": ("도착 가능성 계산", True, False),
    "create_wait_task": ("대기 작업 등록", False, False),
    "list_wait_tasks": ("대기 작업 목록 조회", True, False),
    "end_wait_task": ("대기 작업 종료", False, False),
    "send_card": ("방에 예약 카드 보내기", False, True),
    "send_message": ("방·구성원에게 메시지 보내기", False, True),
    "get_context": ("현재 시각·사용자·방 조회", True, False),
    "list_room_members": ("방 구성원 조회", True, False),
    "search_reservations": ("예약 이름 검색", True, False),
    "complete_draft": ("예약 초안 보완", False, False),
    "list_drafts": ("예약 초안 목록 조회", True, False),
    "discard_draft": ("예약 초안 폐기", False, True),
}
for _spec in TOOL_SPECS:
    if _spec.name in _ANNOTATIONS:
        _spec.title, _spec.read_only, _spec.destructive = _ANNOTATIONS[_spec.name]

TOOLS_BY_NAME: Dict[str, ToolSpec] = {t.name: t for t in TOOL_SPECS}
