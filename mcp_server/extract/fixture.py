"""테스트 모드 전용 이미지 대조. 실제 전사(OCR·비전)가 아니다.

환경변수 EXTRACT_FIXTURE_MODE=1 로 명시적으로 켠 경우에만 쓴다. 켜면 testdata/ 의 동봉 이미지와
바이트(SHA256)가 같은 파일에 한해, 그 이미지에 적힌 내용과 같은 글자를 돌려준다.
동봉 이미지가 아닌 파일은 전사하지 않고 오류로 답한다 (추측해서 채우지 않는다).
운영 모드(기본)에서는 이 모듈을 쓰지 않는다.

이미지별 글자는 해당 이미지와 같은 내용인 testdata/R01/confirmation.txt 에서 만든다.
- confirmation.png                  : 텍스트 그대로
- missing-free-cancellation-date.png: 무료 취소 날짜가 가려진 이미지 → 그 날짜를 [읽을 수 없음] 으로
- conflicting-amount.png            : 결제 금액만 250,000원
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Callable, Dict, Optional

ROOT = Path(__file__).resolve().parents[2]
TESTDATA = ROOT / "testdata"
ENV = "EXTRACT_FIXTURE_MODE"


def enabled() -> bool:
    return os.environ.get(ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def _base() -> str:
    return (TESTDATA / "R01" / "confirmation.txt").read_text(encoding="utf-8")


def _masked(text: str) -> str:
    return text.replace("무료 취소: 2026년 12월 10일 18:00 전까지", "무료 취소: [읽을 수 없음] 18:00 전까지")


def _conflicting(text: str) -> str:
    return text.replace("결제 금액: 240,000원", "결제 금액: 250,000원")


_IMAGES: Dict[str, Callable[[str], str]] = {
    "R01/confirmation.png": lambda t: t,
    "R01/missing-free-cancellation-date.png": _masked,
    "R01/conflicting-amount.png": _conflicting,
}


def lookup(data: bytes) -> Optional[str]:
    """동봉 이미지와 바이트가 같으면 그 이미지의 글자, 아니면 None."""
    digest = hashlib.sha256(data).hexdigest()
    for rel, make in _IMAGES.items():
        f = TESTDATA / rel
        if f.is_file() and hashlib.sha256(f.read_bytes()).hexdigest() == digest:
            return make(_base())
    return None
