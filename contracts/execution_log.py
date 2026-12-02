"""실행 내역 형식: 모든 도구 호출이 하나씩 남긴다."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from . import clock
from .models import Source


class BasisStep(BaseModel):
    """계산 근거 한 단계: 입력 -> 규칙 -> 결과. 실행 내역 화면이 접이식 카드로 보여 준다."""
    title: str  # 예: "권장 처리 시각"
    inputs: List[str] = []  # 예: ["실제 마감 12/10 18:00", "처리 여유 15분(여행별 설정)"]
    rule: str = ""  # 예: "권장 처리 시각 = 실제 마감 - 처리 여유"
    result: str = ""  # 예: "12/10 17:45"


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
    basis: List[BasisStep] = []  # 계산 근거(선택, 하위호환: 없으면 빈 목록)
