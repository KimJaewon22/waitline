"""도메인 모델. 시각은 모두 KST aware datetime."""
from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from .clock import to_kst


class KstModel(BaseModel):
    model_config = {"extra": "forbid"}

    @field_validator("*", mode="after")
    @classmethod
    def _kst(cls, v: Any) -> Any:
        return to_kst(v) if isinstance(v, datetime) else v


class User(KstModel):
    id: str
    name: str


class Room(KstModel):
    id: str  # G01...
    name: str
    owner_id: Optional[str] = None  # 시나리오에 방장 규정 없음
    member_ids: List[str]


class LocationKind(str, Enum):
    PERSONAL = "personal"
    ROOM = "room"
    UNASSIGNED = "unassigned"  # 자동 수신 후 저장 위치 선택 전 (개인에게만 보임)


class ManagedLocation(KstModel):
    """예약이 관리되는 위치: 개인 또는 방."""
    kind: LocationKind
    room_id: Optional[str] = None  # kind == ROOM 일 때 필수


class SourceKind(str, Enum):
    TEST_RESPONSE = "test_response"  # 고정된 테스트 응답 (예: 이동 시간)
    IMAGE = "image"
    PDF = "pdf"
    EVENT = "event"
    MANUAL = "manual"
    TEXT = "text"  # 사용자가 채팅에 붙여 넣은 확인서 글
    USER_ANSWER = "user_answer"  # 누락 항목에 대한 사용자 답변 (예: 무료 취소 기한)
    MODEL_TRANSCRIPTION = "model_transcription"  # 빌더 모델이 이미지에서 옮긴 글. 사용자 확인 전에는 확정값이 아니다


class Source(KstModel):
    """값의 출처와 근거."""
    kind: SourceKind
    ref: str  # 파일 경로 또는 이벤트 id
    evidence: str  # 근거 원문 발췌
    page: Optional[int] = None
    simulated: bool = False  # 연동 시뮬레이션(모의 데이터)


class FeeTier(KstModel):
    """'deadline 까지 처리하면 수수료 부과'. 수수료는 정액(fee_krw) 또는 예약 금액 대비 비율(fee_percent) 중 하나.

    다단계 구간은 FeeTier 여러 개로 표현한다 (Policy.cancel 참고).
    """
    deadline: datetime
    fee_krw: Optional[int] = Field(default=None, ge=0)  # 정액 수수료
    fee_percent: Optional[float] = Field(default=None, ge=0, le=100)  # 예약 금액 대비 %
    note: str = ""
    source: Optional[Source] = None  # 이 구간의 기한·수수료 근거 (확인서 발췌 또는 사용자 답변)

    @model_validator(mode="after")
    def _exactly_one_fee(self) -> "FeeTier":
        if (self.fee_krw is None) == (self.fee_percent is None):
            raise ValueError("fee_krw 와 fee_percent 중 정확히 하나만 지정해야 한다")
        return self

    @property
    def is_free(self) -> bool:
        return self.fee_krw == 0 or self.fee_percent == 0

    def fee_for(self, amount_krw: Optional[int]) -> Optional[int]:
        """이 구간의 수수료(원). 비율 구간인데 예약 금액을 모르면 None (값을 만들지 않는다).
        비율 수수료는 원 단위 미만을 버린다(절사)."""
        if self.fee_krw is not None:
            return self.fee_krw
        if self.fee_percent == 0:
            return 0
        if amount_krw is None or self.fee_percent is None:
            return None
        # float 곱은 1원 오차가 날 수 있어(50,000 x 0.29% = 144.99..) Decimal 로 계산한다
        return int(Decimal(amount_krw) * Decimal(str(self.fee_percent)) / 100)


class ReducePersonRule(KstModel):
    """인원 감소 규정: 감소 기한별 수수료. tiers 의 deadline 까지 감소를 요청하면 그 구간의 수수료가 든다."""
    tiers: List[FeeTier] = []


class AddPersonRule(KstModel):
    """인원 추가 규정. guaranteed_until 전까지 추가가 보장된다."""
    guaranteed_until: datetime
    extra_fee_krw: int = Field(ge=0)  # 추가 1인당 요금
    requires_availability: bool = False  # 잔여 수량 있을 때만 가능
    max_extra_persons: Optional[int] = Field(default=None, ge=1)  # 보장되는 추가 인원 수 (None=자료에 없음)


class Policy(KstModel):
    """취소·변경 규정: 기한과 수수료 목록. registered=False 면 취소·변경 조건 미등록(추측 금지).

    cancel/change 는 구간 여러 개(다단계)를 담는다. 주말·성수기 같은 차등은 예약 이용일에 해당하는
    구간을 추출 시점에 골라 담고, 적용된 요금 구분은 rate_class 에 표시한다.
    """
    registered: bool = True
    # 인원 추가 규정을 읽었는지. False 면 '규정 미확인'이며 '인원 추가 불가'가 아니다.
    # (add_person=None 이면서 True 는 '해당 규정이 없는 예약'. registered 와 분리한 이유: 취소 규정은
    # 읽었는데 인원 추가만 못 읽은 경우에 취소 계산까지 막지 않기 위해서)
    add_person_registered: bool = True
    rate_class: Optional[str] = None  # 적용된 요금 구분 표시용 (예: "주말", "성수기"). 계산에는 쓰지 않는다
    cancel: List[FeeTier] = []
    change: List[FeeTier] = []
    add_person: Optional[AddPersonRule] = None
    # 인원 감소 규정을 읽었는지. False 면 '규정 미확인'이며 '감소 불가'가 아니다 (add_person_registered 와 같은 뜻).
    reduce_person_registered: bool = True
    reduce_person: Optional[ReducePersonRule] = None


class Reservation(KstModel):
    id: str  # R01...
    name: str  # 예약명
    vendor: Optional[str] = None  # 업체 (T10 구분용)
    location: ManagedLocation
    owner_id: str
    use_date: date  # 이용 시작일
    use_end_date: Optional[date] = None  # 숙박 등 기간 예약의 종료일
    use_time: Optional[time] = None  # 체험·식당 시각 (숙박은 체크인 시각)
    use_end_time: Optional[time] = None  # 이용 종료 시각 (숙박은 체크아웃 시각). None=자료에 없음
    party_size: Optional[int] = Field(default=None, ge=1)  # 업체에 등록된 인원 (None=자료에 없음)
    amount_krw: Optional[int] = Field(default=None, ge=0)  # None=자료에 없음
    min_participants: Optional[int] = Field(default=None, ge=1)  # 실제 참여 최소 인원
    arrival_deadline: Optional[datetime] = None  # 식당 등 허용 도착 마감
    external_ref: Optional[str] = None  # 예약 번호
    policy: Policy
    source: Source
    trip_id: Optional[str] = None  # 같은 여행 연결 (분류 전에는 None)
    dedupe_key: Optional[str] = None  # contracts.dedupe.reservation_key. 같은 예약 중복 생성 방지
    version: int = Field(ge=1, default=1)


class AttendanceStatus(str, Enum):
    PENDING = "pending"  # 미정
    YES = "yes"
    NO = "no"


class Attendance(KstModel):
    """여행 단위 참석 상태. 참석 예정·답변 예정과 실제 확정은 구분한다."""
    trip_id: str
    room_id: Optional[str] = None
    user_id: str
    status: AttendanceStatus = AttendanceStatus.PENDING
    expected_reply_at: Optional[datetime] = None  # 답변 예정 시각
    responded_at: Optional[datetime] = None


class ConditionKind(str, Enum):
    MIN_HEADCOUNT = "min_headcount"  # 최소 N명 이상이면 진행
    REQUIRED_PERSON = "required_person"  # 특정인 참석 필수
    CUSTOM = "custom"


class Condition(KstModel):
    id: str
    trip_id: str
    room_id: Optional[str] = None
    kind: ConditionKind
    params: Dict[str, Any] = {}
    created_by: str


class WaitTaskStatus(str, Enum):
    PENDING = "pending"
    DONE = "done"
    CANCELLED = "cancelled"
    FAILED = "failed"


class WaitTask(KstModel):
    """'기다려도 되는 마지막 시점'에 실행될 대기 작업."""
    id: str
    room_id: str
    reservation_id: str
    target_user_id: Optional[str] = None  # 답을 기다리는 대상
    run_at: datetime  # 확인 시각
    last_wait_at: Optional[datetime] = None  # 계산된 권장 처리 시각
    status: WaitTaskStatus = WaitTaskStatus.PENDING
    end_reason: Optional[str] = None  # 종료 이유 기록
    dedupe_key: Optional[str] = None  # 재전달·재실행 중복 방지
    created_by: str
    payload: Dict[str, Any] = {}


class ActionKind(str, Enum):
    """사용자·확인서 기준 처리 기록 종류. 업체 API 로 실제 취소·결제를 호출하는 동작은 없다 (T25)."""
    GUIDE_MANAGEMENT_PAGE = "guide_management_page"  # 관리 페이지 안내(열기)
    CANCEL_INTENT = "cancel_intent"  # 사용자 취소 의사 기록
    USER_REPORTED_DONE = "user_reported_done"  # 사용자 완료 보고 기록
    CONFIRMATION_EVIDENCE = "confirmation_evidence"  # 확인서 근거 기록


class ActionRecord(KstModel):
    id: str
    reservation_id: str
    kind: ActionKind
    actor_id: str
    recorded_at: datetime
    evidence: Optional[Source] = None  # CONFIRMATION_EVIDENCE 에서 필수
    note: str = ""
    dedupe_key: Optional[str] = None
    vendor_confirmed: bool = False  # 항상 False. 업체 취소 성공으로 표시하지 않는다

    @field_validator("vendor_confirmed")
    @classmethod
    def _never_vendor_confirmed(cls, v: bool) -> bool:
        if v:
            raise ValueError("업체 API 를 호출하지 않으므로 vendor_confirmed 는 True 일 수 없다")
        return v

    @model_validator(mode="after")
    def _evidence_required(self) -> "ActionRecord":
        if self.kind == ActionKind.CONFIRMATION_EVIDENCE and self.evidence is None:
            raise ValueError("확인서 근거 기록에는 evidence 가 필요하다")
        return self


class Notification(KstModel):
    """발송한 알림·카드 기록. dedupe_key 가 같으면 다시 발송하지 않는다 (T21)."""
    id: str
    room_id: str
    user_id: Optional[str] = None  # None 이면 방 전체
    card_type: str
    reservation_id: Optional[str] = None
    dedupe_key: str
    sent_at: datetime
    content: Dict[str, Any] = {}
