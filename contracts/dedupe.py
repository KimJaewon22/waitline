"""중복 방지 키. 예약·대기 작업·알림 모두 같은 규칙으로 만든다.

키는 LLM 이 아니라 코드가 입력값에서 결정적으로 계산한다.
같은 키가 이미 처리됐으면 도구는 새로 만들지 않고 기존 결과를 돌려주며
ToolResult.deduplicated=True 로 표시한다.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Optional

from .clock import to_kst


def make_key(kind: str, *parts: object) -> str:
    # 구분자 충돌(값에 '|' 포함)을 막기 위해 구조화(JSON 배열)로 직렬화한다
    raw = json.dumps([kind, *("" if p is None else str(p) for p in parts)], ensure_ascii=False)
    return f"{kind}:{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]}"


def _iso(dt: datetime) -> str:
    return to_kst(dt).isoformat()


def reservation_key(external_ref: Optional[str], source_ref: str,
                    content_sha256: Optional[str] = None) -> str:
    """예약 번호가 있으면 번호 기준, 없으면 원본 파일 내용 해시 기준.
    같은 번호인데 금액 등이 다르면 키는 같고 내용이 달라 → check_duplicate 가 CONFLICT 로 판정."""
    if external_ref:
        return make_key("reservation", external_ref)
    return make_key("reservation-file", content_sha256 or source_ref)


def wait_task_key(reservation_id: str, target_user_id: Optional[str], check_at: datetime) -> str:
    return make_key("wait", reservation_id, target_user_id, _iso(check_at))


def notification_key(room_id: str, user_id: Optional[str], card_type: str,
                     reservation_id: Optional[str], trigger: str) -> str:
    """trigger: 알림을 일으킨 원인 id (예: 대기 작업 id + 단계). 재실행해도 같은 값이어야 한다."""
    return make_key("notify", room_id, user_id, card_type, reservation_id, trigger)


def event_key(event_id: str) -> str:
    return make_key("event", event_id)
