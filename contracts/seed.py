"""기준 데이터 — docs/scenario.md 7장·8장 그대로.

기준 시각 2026-12-10 16:00 KST, 처리 여유 30분.
예약·인물·금액·규정은 모두 검증용 테스트 데이터다.

시나리오에 명시되지 않은 값은 만들어내지 않고 None 으로 둔다
(예: R03·R04·R05 의 금액·인원). 명시 없이 정해야 했던 값은 "가정" 주석으로 표시했다.
"""
from __future__ import annotations

from datetime import date, datetime, time
from typing import Dict, List

from .clock import KST
from .models import (AddPersonRule, Attendance, AttendanceStatus, Condition,
                     ConditionKind, FeeTier, LocationKind, ManagedLocation,
                     Policy, Reservation, Room, Source, SourceKind, User)

BASE_TIME = datetime(2026, 12, 10, 16, 0, tzinfo=KST)
BUFFER_MINUTES = 30  # 처리 여유 시간 (사용자 변경 가능)


def _dt(month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=KST)


# ---------- 사용자·방 (7장) ----------
USER, JISU, MINSU, MOM, COLLEAGUE = "u_user", "u_jisu", "u_minsu", "u_mom", "u_colleague"

USERS: List[User] = [
    User(id=USER, name="총무"),  # 데모 사용자(심사위원 모두 이 사용자로 인식). 팀장 결정 B-4: 팀원 실명 대신 중립 이름
    User(id=JISU, name="지수"),
    User(id=MINSU, name="민수"),
    User(id=MOM, name="어머니"),
    User(id=COLLEAGUE, name="동료"),
]

# 개인 채팅: 각 사용자 본인의 봇 채팅 (방 id 없음, PERSONAL 위치)
ROOMS: List[Room] = [
    Room(id="G01", name="제주 여행방", member_ids=[USER, JISU, MINSU]),
    Room(id="G02", name="가족 여행방", member_ids=[USER, MOM]),
    Room(id="G03", name="회사 모임방", member_ids=[JISU, COLLEAGUE]),  # 사용자는 접근 불가
]

# ---------- 여행 ----------
TRIP_JEJU, TRIP_BUSAN, TRIP_GANGNEUNG = "TRIP_JEJU", "TRIP_BUSAN", "TRIP_GANGNEUNG"
TRIP_JEJU_JAN = "TRIP_JEJU_JAN"  # 같은 제주 여행방의 다른 여행 (5.1.3)

# ---------- 예약 (8장) ----------
_PERSONAL = ManagedLocation(kind=LocationKind.PERSONAL)
_G01 = ManagedLocation(kind=LocationKind.ROOM, room_id="G01")
_G02 = ManagedLocation(kind=LocationKind.ROOM, room_id="G02")
_UNASSIGNED = ManagedLocation(kind=LocationKind.UNASSIGNED)


def _src(kind: SourceKind, rid: str, evidence: str) -> Source:
    return Source(kind=kind, ref=f"testdata/{rid}/", evidence=evidence)


R01 = Reservation(
    id="R01", name="제주 숙소", location=_PERSONAL, owner_id=USER,
    use_date=date(2026, 12, 20), use_end_date=date(2026, 12, 22),
    party_size=2, amount_krw=240_000,
    policy=Policy(
        cancel=[FeeTier(deadline=_dt(12, 10, 18), fee_krw=0, note="무료 취소 (12/10 18:00 전까지)"),
                FeeTier(deadline=_dt(12, 11, 18), fee_krw=30_000, note="취소 수수료 (12/11 18:00 전까지)")],
        add_person=AddPersonRule(guaranteed_until=_dt(12, 11, 15), extra_fee_krw=30_000,
                                 max_extra_persons=1)),  # max_extra_persons: 시나리오 8장 '세 번째 인원 추가'
    source=_src(SourceKind.IMAGE, "R01", "시나리오 8장: 제주 숙소 / 사용자 개인 예약"),
    trip_id=TRIP_JEJU)

R02 = Reservation(
    id="R02", name="제주 체험", location=_G01, owner_id=JISU,  # 가정: T02 에서 지수가 등록
    use_date=date(2026, 12, 21), use_time=time(10, 0),
    party_size=3, amount_krw=90_000, min_participants=3,
    policy=Policy(
        cancel=[FeeTier(deadline=_dt(12, 10, 18), fee_krw=0, note="무료 취소 (12/10 18:00 전까지)"),
                FeeTier(deadline=_dt(12, 11, 18), fee_krw=20_000, note="취소 수수료 (12/11 18:00 전까지)")]),
    source=_src(SourceKind.PDF, "R02", "시나리오 8장: 제주 체험 / 제주 여행방. 실제 참여 인원 최소 3명 필요"),
    trip_id=TRIP_JEJU)

R03 = Reservation(
    id="R03", name="제주 식당", location=_G01, owner_id=USER,  # 가정: 소유자 명시 없음
    use_date=date(2026, 12, 20), use_time=time(18, 30),
    arrival_deadline=_dt(12, 20, 18, 40),
    policy=Policy(
        cancel=[FeeTier(deadline=_dt(12, 10, 18), fee_krw=0, note="무료 취소 (12/10 18:00 전까지)"),
                FeeTier(deadline=_dt(12, 11, 18), fee_krw=10_000, note="취소 수수료 (12/11 18:00 전까지)")]),
    source=_src(SourceKind.MANUAL, "R03", "시나리오 8장: 제주 식당 / 제주 여행방"),
    trip_id=TRIP_JEJU)

R04 = Reservation(
    id="R04", name="부산 숙소", location=_PERSONAL, owner_id=USER,
    use_date=date(2026, 12, 24), use_end_date=date(2026, 12, 25),
    policy=Policy(registered=False),  # 취소 조건 미등록
    source=_src(SourceKind.MANUAL, "R04", "시나리오 8장: 부산 숙소 / 사용자 개인 예약 (목록·권한 검증용)"),
    trip_id=TRIP_BUSAN)

R05 = Reservation(
    id="R05", name="강릉 펜션", location=_G02, owner_id=USER,  # 가정: 소유자 명시 없음
    use_date=date(2026, 12, 27), use_end_date=date(2026, 12, 28),
    policy=Policy(registered=False),  # 취소 조건 미등록
    source=_src(SourceKind.MANUAL, "R05", "시나리오 8장: 강릉 펜션 / 가족 여행방 (목록·권한 검증용)"),
    trip_id=TRIP_GANGNEUNG)

# 5.1.3 "같은 방에 다른 여행 예약도 있다": 제주방(G01)이지만 TRIP_JEJU 가 아닌 다른 여행.
# 이 예약은 TRIP_JEJU 의 영향 계산·대기 알림에 들어가지 않는다. 기준 5건(RESERVATIONS)에는 넣지 않고
# 초기 상태 "5.1.3" 에만 더한다. 날짜·금액은 검증용 가정값.
R07 = Reservation(
    id="R07", name="제주 1월 숙소", location=_G01, owner_id=JISU,  # 가정: 소유자 명시 없음
    use_date=date(2027, 1, 15), use_end_date=date(2027, 1, 16),
    party_size=2, amount_krw=180_000,
    policy=Policy(
        cancel=[FeeTier(deadline=datetime(2027, 1, 10, 18, 0, tzinfo=KST), fee_krw=0,
                        note="무료 취소 (1/10 18:00 전까지)")]),
    source=Source(kind=SourceKind.MANUAL, ref="contracts.seed.R07", simulated=True,
                  evidence="5.1.3 검증용 가정 데이터: 제주 여행방의 다른 여행 예약"),
    trip_id=TRIP_JEJU_JAN)

# R06 은 기준 상태에서 '미등록'. 이벤트 IMPORT-001 이 주입되면 아래 초안이 생성되어
# 저장 위치 선택 전(UNASSIGNED)까지 사용자 개인에게만 보인다.
R06_AFTER_IMPORT = Reservation(
    id="R06", name="제주 렌터카", location=_UNASSIGNED, owner_id=USER,
    use_date=date(2026, 12, 20), use_end_date=date(2026, 12, 22),
    external_ref="SIM-CAR-006",
    policy=Policy(registered=False),
    source=Source(kind=SourceKind.EVENT, ref="IMPORT-001", evidence="연동 시뮬레이션", simulated=True))

# 기준 상태에 등록된 예약 5건 (T08: 개인 R01·R04, 제주방 R02·R03, 가족방 R05)
RESERVATIONS: List[Reservation] = [R01, R02, R03, R04, R05]
UNREGISTERED_IDS: List[str] = ["R06"]

# 심사용 초기 상태 두 종류 (test_reset). 예약 위치·여행 연결은 각 예약 정의 그대로 고정하고,
# 참석(ATTENDANCES)·조건(CONDITIONS)은 두 상태가 같다. 대기 작업은 어느 쪽도 없는 상태에서 시작한다.
SCENARIOS = ("4.1", "5.x", "5.1.3")


def scenario_reservations(scenario: str) -> List[Reservation]:
    """4.1: R01 이 없는 4건(개인 1 부산·제주방 2·가족방 1). 5.x: R01 이 개인 예약인 기준 5건. 5.1.3: 5.x 에 같은 방의 다른 여행 예약 R07 을 더한 6건."""
    if scenario == "4.1":
        return [r for r in RESERVATIONS if r.id != "R01"]
    if scenario == "5.x":
        return list(RESERVATIONS)
    if scenario == "5.1.3":
        return list(RESERVATIONS) + [R07]
    raise ValueError(f"알 수 없는 초기 상태입니다: {scenario}")

# 테스트 이벤트 (모의 예약 수신)
EVENTS: List[Dict[str, object]] = [
    {"event_id": "IMPORT-001", "reservation_id": "R06", "external_ref": "SIM-CAR-006",
     "target_user_id": USER, "source": "연동 시뮬레이션", "simulated": True},
]

# ---------- 참석·조건 (7장) ----------
# 사용자·지수 참석 확정, 민수 미정(답변 예정 12/10 16:30)
ATTENDANCES: List[Attendance] = [
    Attendance(trip_id=TRIP_JEJU, room_id="G01", user_id=USER, status=AttendanceStatus.YES, responded_at=BASE_TIME),
    Attendance(trip_id=TRIP_JEJU, room_id="G01", user_id=JISU, status=AttendanceStatus.YES, responded_at=BASE_TIME),
    Attendance(trip_id=TRIP_JEJU, room_id="G01", user_id=MINSU, status=AttendanceStatus.PENDING,
               expected_reply_at=_dt(12, 10, 16, 30)),
]

# 기본 여행 진행 조건: 사용자·지수 2명만으로도 제주 여행 진행
CONDITIONS: List[Condition] = [
    Condition(id="C01", trip_id=TRIP_JEJU, room_id="G01", kind=ConditionKind.MIN_HEADCOUNT,
              params={"min_headcount": 2}, created_by=USER),
]

# 이동 시간 테스트 (8장): 제주공항 → R03. 테스트용 고정 응답이며 다른 경로에 재사용 금지.
TRAVEL_TEST = {
    "origin": "제주공항", "destination_reservation_id": "R03",
    "travel_minutes": 40, "extra_buffer_minutes": 10,
    "arrival_before": _dt(12, 20, 17), "arrival_after": _dt(12, 20, 18),
    "source_label": "테스트용 이동 시간",
}


def snapshot() -> Dict[str, list]:
    return {"users": USERS, "rooms": ROOMS, "reservations": RESERVATIONS,
            "attendances": ATTENDANCES, "conditions": CONDITIONS}
