"""실행 내역 형식: 모든 도구 호출이 하나씩 남긴다."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from . import clock
from .models import Source


class ExecutionRecord(BaseModel):
    tool: str
    input_summary: str
    ok: bool
    error: Optional[str] = None
    before: Optional[Dict[str, Any]] = None  # 변경 전 상태
    after: Optional[Dict[str, Any]] = None  # 변경 후 상태
    sources: List[Source] = []
    at: datetime = Field(default_factory=clock.now)
    actor_id: Optional[str] = None
