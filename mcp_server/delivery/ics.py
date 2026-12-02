"""캘린더(.ics, RFC 5545) 내보내기. 표준 라이브러리만 사용한다. (전달 채널: 구현됨)

- 예약 일정  : 이용일(시각이 있으면 시각 포함, 없으면 종일) VEVENT, 하루 전 알림 VALARM
- 결정 기한  : 무료 취소·변경 마감 VEVENT. 처리 권장 시각(마감 - 여유시간)에 VALARM 으로 알린다.
시각은 UTC(Z)로 내보내 VTIMEZONE 없이도 어떤 캘린더 앱에서나 같은 순간으로 읽힌다.
UID 는 예약 id·종류로 결정되어, 다시 내려받아 가져와도 중복 일정이 생기지 않고 갱신된다.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Callable, Iterable, Union

from contracts import clock
from contracts.models import Reservation

PRODID = "-//be-xx-agent//reservation-helper//KO"
DEFAULT_BUFFER_MINUTES = 30
DEFAULT_DURATION = timedelta(hours=1)


def escape(text: str) -> str:
    return (text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n"))


def fold(line: str) -> list[str]:
    """RFC 5545 3.1: 75 옥텟 초과 줄은 접고 이어지는 줄은 공백으로 시작한다. 글자(UTF-8)를 쪼개지 않는다."""
    out, current, size = [], "", 0
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > 75:
            out.append(current)
            current, size = " " + ch, 1 + n
        else:
            current += ch
            size += n
    out.append(current)
    return out


def _utc(dt: datetime) -> str:
    return clock.to_kst(dt).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _day(d: date) -> str:
    return d.strftime("%Y%m%d")


def _alarm(description: str, trigger: str) -> list[str]:
    return ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{escape(description)}",
            f"TRIGGER:{trigger}", "END:VALARM"]


def _event(uid: str, stamp: str, summary: str, description: str, start: list[str],
           alarms: list[list[str]]) -> list[str]:
    lines = ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{stamp}", *start,
             f"SUMMARY:{escape(summary)}", f"DESCRIPTION:{escape(description)}",
             "TRANSP:TRANSPARENT"]
    for alarm in alarms:
        lines += alarm
    return lines + ["END:VEVENT"]


def reservation_events(r: Reservation, stamp: str, buffer_minutes: int) -> list[list[str]]:
    events = []
    where = f" ({r.vendor})" if r.vendor else ""
    if r.use_time is not None:
        begin = clock.to_kst(datetime.combine(r.use_date, r.use_time))
        end = begin + DEFAULT_DURATION
        if r.use_end_time is not None:  # 체크아웃 등 종료 시각이 있으면 그대로 쓴다 (종료 날짜가 없으면 이용일 당일)
            stop = clock.to_kst(datetime.combine(r.use_end_date or r.use_date, r.use_end_time))
            if stop > begin:
                end = stop
        start = [f"DTSTART:{_utc(begin)}", f"DTEND:{_utc(end)}"]
    else:
        last = r.use_end_date or r.use_date
        start = [f"DTSTART;VALUE=DATE:{_day(r.use_date)}",
                 f"DTEND;VALUE=DATE:{_day(last + timedelta(days=1))}"]  # DTEND 는 배타적
    events.append(_event(f"{r.id}-use@be-xx-agent", stamp, f"{r.name}{where}",
                         f"예약 {r.id}" + (f" / 예약번호 {r.external_ref}" if r.external_ref else ""),
                         start, [_alarm(f"내일 일정: {r.name}", "-P1D")]))
    # 무료(수수료 0) 단계의 마감만 '결정 기한'으로 내보낸다. 유료 단계 마감은 결정 기한이 아니다.
    if not r.policy.registered:
        return events  # 규정 미확인: 남은 구간을 확정 마감·알람으로 내보내지 않는다(추측 금지)
    for label, tiers in (("취소", r.policy.cancel), ("변경", r.policy.change)):
        for tier in tiers:
            if not tier.is_free:
                continue
            kind = "cancel" if label == "취소" else "change"
            alarms = [_alarm(f"{r.name} 무료 {label} 마감까지 {buffer_minutes}분 남았습니다. 지금 결정하세요.",
                             f"-PT{buffer_minutes}M"),
                      _alarm(f"{r.name} 무료 {label} 마감이 내일입니다.", "-P1D")]
            events.append(_event(
                f"{r.id}-{kind}-deadline@be-xx-agent", stamp, f"[결정 기한] {r.name} 무료 {label} 마감",
                f"이 시각까지 무료로 {label}할 수 있습니다. 처리 권장은 마감 {buffer_minutes}분 전입니다. "
                "일행 응답을 기다리는 중이라면 그 전에 결정하세요.",
                [f"DTSTART:{_utc(tier.deadline)}", f"DTEND:{_utc(tier.deadline + timedelta(minutes=1))}"],
                alarms))
    return events


def build_calendar(reservations: Iterable[Reservation], *,
                   buffer_minutes: Union[int, Callable[[Reservation], int]] = DEFAULT_BUFFER_MINUTES,
                   name: str = "예약 도우미") -> str:
    stamp = _utc(clock.now())
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:{PRODID}", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", f"X-WR-CALNAME:{escape(name)}", "X-WR-TIMEZONE:Asia/Seoul"]
    for r in reservations:
        buffer = buffer_minutes(r) if callable(buffer_minutes) else buffer_minutes  # 여행별 처리 여유 시간
        for event in reservation_events(r, stamp, buffer):
            lines += event
    lines.append("END:VCALENDAR")
    return "\r\n".join(part for line in lines for part in fold(line)) + "\r\n"
