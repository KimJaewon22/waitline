"""현재 시각의 단일 출처. 코드 어디서도 datetime.now()를 직접 쓰지 않는다.

테스트·시연에서는 set_now()/advance()로 시각을 바꾼다. 모든 시각은 Asia/Seoul(KST).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable, Optional
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")

_override: Optional[datetime] = None
_provider: Callable[[], datetime] = lambda: datetime.now(KST)  # 이 파일에서만 허용


def to_kst(dt: datetime) -> datetime:
    """naive 값은 KST로 간주, aware 값은 KST로 변환."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=KST)
    return dt.astimezone(KST)


def now() -> datetime:
    """현재 시각(KST, aware)."""
    return to_kst(_override) if _override is not None else _provider()


def set_now(dt: datetime) -> None:
    global _override
    _override = to_kst(dt)


def advance(delta: timedelta) -> datetime:
    set_now(now() + delta)
    return now()


def reset() -> None:
    """고정 시각 해제 (실제 시각 사용)."""
    global _override
    _override = None
