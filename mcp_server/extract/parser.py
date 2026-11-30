"""예약 확인서 글자에서 예약 정보를 뽑는 규칙 파서 (LLM 없음 → 같은 입력이면 항상 같은 결과).

원칙
- 확인서에 없는 값은 추측해서 채우지 않는다. 못 찾으면 missing 에 남긴다.
- 같은 항목에 서로 다른 값이 여러 개면 첫 번째를 고르지 않고 '애매함'으로 missing 처리한다.
- 연도가 없는 날짜는 문서 안의 연도가 하나뿐일 때만 그 연도를 쓴다. 여러 개면 애매함.
- '내일까지'처럼 기준일이 필요한 상대 날짜는 계산하지 않고 missing 처리한다.
- '[읽을 수 없음]' 표시가 있는 줄의 값은 쓰지 않는다 (가려진 자료, T03).

지원 표기 (정우진 님과 합의할 테스트 확인서 형식, docs 참고)
  예약번호: STAY-0001          이용 기간: 2026-12-20 ~ 2026-12-22
  상품명: 제주 숙소             이용 일시: 2026-12-21 10:00
  예약 인원: 2명                결제 금액: 240,000원
  최소 참여 인원: 3명           허용 도착 마감: 18:40
  - 2026-12-10 18:00 전까지 취소: 무료
  - 2026-12-11 18:00 전까지 취소: 수수료 30,000원
  - 2026-12-11 15:00 전까지 1명 추가 보장 (1인당 30,000원)
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Dict, List, Optional, Tuple

from contracts.clock import KST

UNREADABLE_MARKERS = ("[읽을 수 없음]", "[UNREADABLE]", "[가려짐]")
RELATIVE_WORDS = ("오늘", "내일", "모레", "글피", "익일", "당일", "전날")

# ---------- 날짜·시각 ----------
_FULL_DATE = re.compile(r"(?P<y>20\d{2})\s*[.\-/년]\s*(?P<m>\d{1,2})\s*[.\-/월]\s*(?P<d>\d{1,2})\s*일?")
_SHORT_DATE = re.compile(r"(?<![\d.\-/])(?P<m>\d{1,2})\s*(?:[./]|월\s*)(?P<d>\d{1,2})\s*일?(?![\d.\-/])")
_TIME = re.compile(r"(?P<ampm>오전|오후)?\s*(?P<h>\d{1,2})\s*(?::\s*(?P<mi>\d{2})|시(?:\s*(?P<mi2>\d{1,2})\s*분)?)")
_AMOUNT = re.compile(r"(?P<n>\d{1,3}(?:,\d{3})+|\d+)\s*원")
_PERSONS = re.compile(r"(?P<n>\d+)\s*(?:명|인)(?!당)")


@dataclass
class DateHit:
    month: int
    day: int
    year: Optional[int]  # None 이면 연도 표기 없음
    start: int
    end: int


def find_dates(line: str) -> List[DateHit]:
    hits: List[DateHit] = []
    taken: List[Tuple[int, int]] = []
    for m in _FULL_DATE.finditer(line):
        hits.append(DateHit(int(m["m"]), int(m["d"]), int(m["y"]), m.start(), m.end()))
        taken.append((m.start(), m.end()))
    for m in _SHORT_DATE.finditer(line):
        if any(s <= m.start() < e for s, e in taken):
            continue
        # '18:00' 같은 시각이나 '30,000' 같은 금액을 날짜로 보지 않는다
        if ":" in line[m.start():m.end()]:
            continue
        hits.append(DateHit(int(m["m"]), int(m["d"]), None, m.start(), m.end()))
    return sorted(hits, key=lambda h: h.start)


def find_time(text: str) -> Optional[time]:
    """문자열에서 첫 시각. 날짜 숫자와 겹치지 않도록 호출 쪽에서 날짜 뒤 부분만 넘긴다."""
    for m in _TIME.finditer(text):
        h = int(m["h"])
        mi = int(m["mi"] or m["mi2"] or 0)
        if m["ampm"] == "오후" and h < 12:
            h += 12
        if m["ampm"] == "오전" and h == 12:
            h = 0
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return time(h, mi)
    return None


def find_amounts(line: str) -> List[int]:
    return [int(m["n"].replace(",", "")) for m in _AMOUNT.finditer(line)]


# ---------- 결과 ----------
@dataclass
class Parsed:
    values: Dict[str, object] = field(default_factory=dict)
    evidence: Dict[str, str] = field(default_factory=dict)  # 필드 → 근거 원문 줄
    missing: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)  # 애매함·가려짐 등 사람이 읽을 이유

    def miss(self, name: str, why: str) -> None:
        if name not in self.missing:
            self.missing.append(name)
        self.notes.append(f"{name}: {why}")


# ---------- 줄 단위 도우미 ----------
_LABELS = {
    "external_ref": r"예약\s*번호|주문\s*번호|booking\s*(?:no|number)",
    "name": r"상품\s*명|예약\s*명|상품|숙소\s*명|체험\s*명|식당\s*명",
    "vendor": r"업체\s*명?|판매처|숙소|호스트",
    "use_period": r"이용\s*기간|숙박\s*기간|이용\s*일시|이용\s*일자|이용\s*일|체크인|일정|예약\s*일시",
    "party_size": r"예약\s*인원|이용\s*인원|투숙\s*인원|인원",
    "amount_krw": r"결제\s*금액|총\s*결제\s*금액|총\s*금액|총액|결제액|금액",
    "min_participants": r"최소\s*(?:참여|참가|진행)?\s*인원",
    "arrival_deadline": r"허용\s*도착\s*마감|도착\s*마감|입장\s*마감",
}


def _label_value(line: str, key: str) -> Optional[str]:
    """'라벨: 값' 또는 표 '| 라벨 | 값 |' 형태에서 값을 꺼낸다."""
    pat = _LABELS[key]
    m = re.match(rf"^\s*[-*•|]?\s*(?:{pat})\s*(?:\(.*?\))?\s*[:：|]\s*(?P<v>.+?)\s*\|?\s*$", line, re.IGNORECASE)
    return m["v"].strip() if m else None


def _is_unreadable(line: str) -> bool:
    return any(mark in line for mark in UNREADABLE_MARKERS)


def _has_relative(line: str) -> bool:
    return any(w in line for w in RELATIVE_WORDS)


class _Doc:
    def __init__(self, text: str):
        self.lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        years = {h.year for ln in self.lines for h in find_dates(ln) if h.year}
        self.base_year: Optional[int] = years.pop() if len(years) == 1 else None
        self.multi_year = len(years) > 0 if self.base_year is None else False  # 연도가 2개 이상

    def resolve(self, hit: DateHit) -> Optional[date]:
        year = hit.year or self.base_year
        if year is None:
            return None
        try:
            return date(year, hit.month, hit.day)
        except ValueError:
            return None


def _collect(doc: _Doc, key: str, p: Parsed) -> List[Tuple[str, str]]:
    """라벨이 붙은 (값, 원문 줄) 목록. 가려진 줄은 기록만 하고 값으로 쓰지 않는다."""
    found = []
    # '최소 참여 인원'이 '인원' 라벨에 잡히지 않게, 더 구체적인 라벨이 있는 줄은 제외한다
    for ln in doc.lines:
        if key == "party_size" and re.search(_LABELS["min_participants"], ln):
            continue
        if key == "vendor" and re.search(_LABELS["name"], ln):
            continue
        v = _label_value(ln, key)
        if v is None:
            continue
        if _is_unreadable(v):
            p.notes.append(f"{key}: 가려지거나 읽을 수 없는 값")
            found.append(("__UNREADABLE__", ln))
            continue
        found.append((v, ln))
    return found


def _single(p: Parsed, key: str, candidates: List[Tuple[object, str]], required: bool = True) -> None:
    """후보가 하나로 모이면 채택, 서로 다르면 애매함, 없으면 (필수일 때) missing."""
    readable = [(v, ln) for v, ln in candidates if v != "__UNREADABLE__"]
    if len(readable) < len(candidates):
        p.miss(key, "가려지거나 읽을 수 없음")
        return
    distinct = {v for v, _ in readable}
    if len(distinct) > 1:
        p.miss(key, f"서로 다른 값 {len(distinct)}개 ({', '.join(map(str, sorted(distinct, key=str)))})")
        return
    if not readable:
        if required:
            p.miss(key, "확인서에서 찾지 못함")
        return
    value, line = readable[0]
    p.values[key] = value
    p.evidence[key] = line


# ---------- 규정 줄 ----------
def _deadline_on(doc: _Doc, line: str, p: Parsed, field_name: str) -> Optional[datetime]:
    if _is_unreadable(line):
        p.miss(field_name, "기한이 가려지거나 읽을 수 없음")
        return None
    hits = find_dates(line)
    if not hits:
        why = "기준일이 필요한 상대 날짜" if _has_relative(line) else "기한 날짜를 찾지 못함"
        p.miss(field_name, why)
        return None
    d = doc.resolve(hits[0])
    if d is None:
        p.miss(field_name, "연도를 확정할 수 없음 (문서에 연도 표기가 없거나 여러 개)")
        return None
    t = find_time(line[hits[0].end:])
    if t is None:
        p.miss(field_name, "기한 시각이 없음")
        return None
    return datetime.combine(d, t, tzinfo=KST)


def _norm(line: str) -> str:
    """표 줄('| a | b |')과 일반 줄('a b')을 같은 모양으로 맞춘다."""
    return " ".join(line.replace("|", " ").replace(":", " ").split())


def _parse_cancel(doc: _Doc, p: Parsed) -> Tuple[List[dict], bool]:
    """취소 규정 구간 목록과 '완전한지' 여부."""
    tiers, complete, seen_cancel, done = [], True, False, set()
    for ln in doc.lines:
        if "취소" not in ln:
            continue
        if not (find_dates(ln) or _is_unreadable(ln) or _has_relative(ln)):
            continue  # '취소 규정', '| 취소 시점 | 수수료 |' 같은 제목 줄, '이후 취소: 환불 불가' 같은 기한 없는 안내
        key = _norm(ln)
        if key in done:
            continue  # PDF 에서 글자와 표로 같은 줄이 두 번 나온 경우
        done.add(key)
        seen_cancel = True
        deadline = _deadline_on(doc, ln, p, "policy.cancel")
        if "무료" in ln:
            fee = 0
        else:
            amounts = find_amounts(ln)
            fee = amounts[0] if len(amounts) == 1 else None
            if fee is None:
                p.miss("policy.cancel", f"수수료 금액을 하나로 정할 수 없음: {ln}")
        if deadline is None or fee is None:
            complete = False
            continue
        tiers.append({"deadline": deadline, "fee_krw": fee, "note": ln})
        p.evidence.setdefault("policy.cancel", "")
        p.evidence["policy.cancel"] = (p.evidence["policy.cancel"] + " / " + ln).strip(" /")
    if not seen_cancel:
        p.miss("policy.cancel", "취소 규정을 찾지 못함")
        complete = False
    # 같은 기한에 수수료가 다르게 적혀 있으면 어느 쪽도 고르지 않는다
    by_deadline: Dict[datetime, set] = {}
    for t in tiers:
        by_deadline.setdefault(t["deadline"], set()).add(t["fee_krw"])
    clash = [d for d, fees in by_deadline.items() if len(fees) > 1]
    if clash:
        p.miss("policy.cancel", "같은 기한에 서로 다른 수수료가 적혀 있음")
        tiers = [t for t in tiers if t["deadline"] not in clash]
        complete = False
    tiers = list({(t["deadline"], t["fee_krw"]): t for t in tiers}.values())
    tiers.sort(key=lambda t: t["deadline"])
    return tiers, complete and bool(tiers)


def _parse_add_person(doc: _Doc, p: Parsed) -> Optional[dict]:
    lines = [ln for ln in doc.lines if re.search(r"인원\s*추가|추가\s*인원|\d+\s*명\s*(?:까지\s*)?추가", ln)
             and (find_dates(ln) or _is_unreadable(ln) or _has_relative(ln) or find_amounts(ln))]
    lines = list({_norm(ln): ln for ln in reversed(lines)}.values())[::-1]  # PDF 글자·표 중복 줄은 하나로 (원문 유지)
    if not lines:
        return None  # 인원 추가 규정이 없는 예약 (체험·식당 등)
    if len(lines) > 1:
        p.miss("policy.add_person", f"인원 추가 규정 줄이 {len(lines)}개라 하나로 정할 수 없음")
        return None
    ln = lines[0]
    p.evidence["policy.add_person"] = ln
    if "보장" not in ln:
        # 명시적으로 '보장'된 경우만 guaranteed_until 을 둔다 (단순 '가능'과 혼동 금지)
        p.miss("policy.add_person", "추가 '보장' 기한이 명시되지 않음")
        return None
    deadline = _deadline_on(doc, ln, p, "policy.add_person.guaranteed_until")
    per_person = re.search(r"(?:1\s*인|1\s*명|인)\s*당\s*(?P<n>\d{1,3}(?:,\d{3})+|\d+)\s*원", ln)
    fee = int(per_person["n"].replace(",", "")) if per_person else None
    if fee is None:
        p.miss("policy.add_person.extra_fee_krw", "추가 요금이 1인당인지 명시되지 않음")
    persons = re.search(r"(?P<n>\d+)\s*명\s*(?:까지\s*)?추가", ln)
    if deadline is None or fee is None:
        return None
    return {
        "guaranteed_until": deadline,
        "extra_fee_krw": fee,
        "requires_availability": bool(re.search(r"잔여|여유분|가능\s*시|있을\s*때", ln)),
        "max_extra_persons": int(persons["n"]) if persons else None,
    }


# ---------- 진입점 ----------
def parse_text(text: str) -> Parsed:
    p = Parsed()
    doc = _Doc(text)

    _single(p, "external_ref", _collect(doc, "external_ref", p), required=False)
    _single(p, "name", _collect(doc, "name", p))
    _single(p, "vendor", _collect(doc, "vendor", p), required=False)

    # 이용일(·종료일·시각)
    periods = _collect(doc, "use_period", p)
    parsed_periods = []
    for v, ln in periods:
        if v == "__UNREADABLE__":
            parsed_periods.append(("__UNREADABLE__", ln))
            continue
        hits = find_dates(v)
        if not hits:
            p.miss("use_date", "기준일이 필요한 상대 날짜" if _has_relative(v) else f"날짜를 읽을 수 없음: {v}")
            continue
        start = doc.resolve(hits[0])
        end = doc.resolve(hits[1]) if len(hits) > 1 else None
        if start is None or (len(hits) > 1 and end is None):
            p.miss("use_date", "연도를 확정할 수 없음")
            continue
        t = find_time(v[hits[0].end:hits[1].start] if len(hits) > 1 else v[hits[0].end:])
        parsed_periods.append(((start, end, t), ln))
    _single(p, "use_period", parsed_periods)
    if "use_period" in p.missing:
        p.missing[p.missing.index("use_period")] = "use_date"
    if "use_period" in p.values:
        start, end, t = p.values.pop("use_period")
        line = p.evidence.pop("use_period")
        p.values["use_date"] = start
        p.evidence["use_date"] = line
        if end:
            p.values["use_end_date"] = end
        if t:
            p.values["use_time"] = t

    def _int_field(key: str, finder, required: bool) -> None:
        cands = []
        for v, ln in _collect(doc, key, p):
            if v == "__UNREADABLE__":
                cands.append((v, ln))
                continue
            nums = finder(v)
            if len(nums) == 1:
                cands.append((nums[0], ln))
            else:
                p.miss(key, f"값을 하나로 정할 수 없음: {v}")
        _single(p, key, cands, required=required)

    _int_field("party_size", lambda v: [int(m["n"]) for m in _PERSONS.finditer(v)], required=False)
    _int_field("amount_krw", find_amounts, required=False)
    _int_field("min_participants", lambda v: [int(m["n"]) for m in _PERSONS.finditer(v)], required=False)
    if "party_size" not in p.values and "party_size" not in p.missing:
        p.miss("party_size", "확인서에서 찾지 못함")
    if "amount_krw" not in p.values and "amount_krw" not in p.missing:
        p.miss("amount_krw", "확인서에서 찾지 못함")

    # 허용 도착 마감 (식당 등): 이용일 기준 시각
    arrivals = _collect(doc, "arrival_deadline", p)
    if arrivals and "use_date" in p.values:
        cands = []
        for v, ln in arrivals:
            t = find_time(v) if v != "__UNREADABLE__" else None
            cands.append((datetime.combine(p.values["use_date"], t, tzinfo=KST) if t else "__UNREADABLE__", ln))
        _single(p, "arrival_deadline", cands, required=False)

    tiers, complete = _parse_cancel(doc, p)
    p.values["cancel"] = tiers
    p.values["policy_complete"] = complete
    p.values["add_person"] = _parse_add_person(doc, p)
    return p
