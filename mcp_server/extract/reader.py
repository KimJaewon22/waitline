"""확인서 파일을 글자로 바꾸는 층. 해석(값 뽑기)은 parser.py 가 한다.

- .txt/.md : 그대로 읽는다 (사용자가 붙여넣은 텍스트를 웹이 파일로 저장한 경우)
- .pdf     : pdfplumber 로 쪽별 글자 + 표(행을 '| a | b |' 줄로)를 읽는다
- 이미지    : 전사 백엔드(LLM 비전 등)가 '보이는 글자만 그대로' 옮겨 적는다.
             결과는 파일 SHA256 + 백엔드 이름 + 프롬프트 버전으로 캐시해 재실행 시 같은 글자를 쓴다.
             실패·빈 결과는 캐시하지 않는다. 백엔드는 vision.py 가 환경 변수로 연결한다(set_transcriber).

테스트 모드: EXTRACT_FIXTURE_MODE=1 로 명시적으로 켠 경우에만, 전사 백엔드가 없을 때 testdata/ 동봉 이미지와의
바이트 대조 결과(fixture.py)를 쓴다. 운영 모드에서는 백엔드가 없으면 오류로 답한다.

보안: 허용된 폴더 밖의 파일은 읽지 않는다. 기본 허용은 uploads/ 하나뿐이고,
테스트 등에서 더 열려면 EXTRACT_ALLOWED_DIRS(os.pathsep 로 구분) 또는 allowed_dirs(extra=...) 로 '추가'한다.
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, List, Optional

from contracts.models import SourceKind

from . import fixture

ROOT = Path(__file__).resolve().parents[2]
TEXT_EXT = {".txt", ".md"}
PDF_EXT = {".pdf"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}
MAX_BYTES = 20 * 1024 * 1024
MIN_PAGE_CHARS = 20  # 쪽 글자가 이보다 적으면 글자 정보 없음(스캔본) 으로 본다

# 이미지 전사 백엔드에 줄 지시문. 바꾸면 PROMPT_VERSION 을 올려 캐시를 새로 만든다.
TRANSCRIBE_PROMPT = (
    "이미지에 보이는 글자를 줄바꿈과 표 구조를 유지하며 그대로 옮겨 적어라. "
    "해석·요약·보정하지 말고, 흐리거나 가려져 읽을 수 없는 부분은 [읽을 수 없음] 으로 적어라."
)
PROMPT_VERSION = "v1"

Transcriber = Callable[[bytes, str], str]  # (이미지 바이트, mime) → 전사 글자
_transcriber: Optional[Transcriber] = None
_transcriber_name = ""


class ReadError(Exception):
    """code: not_found / permission_denied / invalid_input / tool_failure"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass
class Document:
    text: str
    kind: SourceKind
    sha256: str
    pages_without_text: List[int] = field(default_factory=list)


def set_transcriber(fn: Optional[Transcriber], name: str = "custom") -> None:
    """이미지 전사 백엔드 연결 (빌더·모델 확정 후). None 이면 해제."""
    global _transcriber, _transcriber_name
    _transcriber, _transcriber_name = fn, name if fn else ""


def allowed_dirs(extra: Optional[Iterable[str]] = None) -> List[Path]:
    """읽기를 허용하는 폴더. uploads/ 는 항상 포함하고, 환경변수 EXTRACT_ALLOWED_DIRS 와 extra 는 추가분이다."""
    env = os.environ.get("EXTRACT_ALLOWED_DIRS")
    dirs = [str(ROOT / "uploads"), *(env.split(os.pathsep) if env else []), *(extra or [])]
    return [Path(d).resolve() for d in dirs if d]


def _cache_dir() -> Path:
    return Path(os.environ.get("EXTRACT_CACHE_DIR", ROOT / ".cache" / "transcripts"))


def _check_path(file_path: str, extra: Optional[Iterable[str]] = None) -> Path:
    path = Path(file_path)
    if not path.is_absolute():
        path = ROOT / path
    path = path.resolve()
    if not any(path == d or d in path.parents for d in allowed_dirs(extra)):
        # 파일 존재 여부도 알려주지 않는다
        raise ReadError("permission_denied", "허용되지 않은 위치의 파일입니다.")
    if not path.is_file():
        raise ReadError("not_found", f"파일을 찾을 수 없습니다: {path.name}")
    if path.stat().st_size == 0:
        raise ReadError("invalid_input", f"빈 파일입니다: {path.name}")
    if path.stat().st_size > MAX_BYTES:
        raise ReadError("invalid_input", f"파일이 너무 큽니다(20MB 초과): {path.name}")
    return path


def _read_pdf(path: Path) -> tuple[str, List[int]]:
    import pdfplumber  # 지연 import (텍스트만 쓰는 환경에서도 모듈 import 가능하게)

    blocks, empty = [], []
    try:
        with pdfplumber.open(path) as pdf:
            for number, page in enumerate(pdf.pages, start=1):
                text = page.extract_text() or ""
                rows = []
                for table in page.extract_tables():
                    # 칸이 하나뿐인 '표'는 페이지 테두리일 뿐이라 건너뛴다 (본문 전체가 한 줄로 또 나와 오판을 부른다)
                    if all(sum(1 for c in row if c and str(c).strip()) <= 1 for row in table):
                        continue
                    for row in table:
                        cells = [" ".join(str(c or "").split()) for c in row]
                        if any(cells):
                            rows.append("| " + " | ".join(cells) + " |")
                if len(text.replace(" ", "").replace("\n", "")) < MIN_PAGE_CHARS:
                    empty.append(number)
                blocks.append("\n".join([text, *rows]))
    except Exception as e:
        raise ReadError("invalid_input", f"PDF 를 열 수 없습니다({type(e).__name__}): {path.name}") from e
    return "\n".join(blocks), empty


def _read_image(path: Path, data: bytes, digest: str) -> str:
    if _transcriber is None:
        if fixture.enabled():  # 테스트 모드: 동봉 이미지만 대조 (캐시하지 않는다)
            text = fixture.lookup(data)
            if text is None:
                raise ReadError("tool_failure", "테스트 모드에서는 testdata/ 동봉 이미지만 읽을 수 있습니다. 텍스트나 PDF 로 올려 주세요.")
            return text
        raise ReadError("tool_failure", "이미지 전사 백엔드가 아직 연결되지 않았습니다. 텍스트나 PDF 로 올려 주세요.")
    cache = _cache_dir() / f"{digest}.{_transcriber_name}.{PROMPT_VERSION}.txt"
    if cache.is_file():
        return cache.read_text(encoding="utf-8")
    mime = {"jpg": "image/jpeg", "jpeg": "image/jpeg"}.get(path.suffix[1:].lower(), f"image/{path.suffix[1:].lower()}")
    try:
        text = _transcriber(data, mime)
    except Exception as e:
        raise ReadError("tool_failure", f"이미지 전사에 실패했습니다({type(e).__name__}).") from e
    if not text or not text.strip():
        raise ReadError("invalid_input", "이미지에서 글자를 읽지 못했습니다.")  # 빈 결과는 캐시하지 않는다
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(text, encoding="utf-8")
    return text


def load_document(file_path: str, extra_dirs: Optional[Iterable[str]] = None) -> Document:
    path = _check_path(file_path, extra_dirs)
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    ext = path.suffix.lower()

    if ext in TEXT_EXT:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                text = data.decode("cp949")  # 한글 윈도우 메모장 'ANSI' 저장 파일
            except UnicodeDecodeError as e:
                raise ReadError("invalid_input", f"UTF-8 또는 CP949 텍스트가 아닙니다: {path.name}") from e
        return Document(text, SourceKind.MANUAL, digest)
    if ext in PDF_EXT:
        text, empty = _read_pdf(path)
        return Document(text, SourceKind.PDF, digest, empty)
    if ext in IMAGE_EXT:
        return Document(_read_image(path, data, digest), SourceKind.IMAGE, digest)
    raise ReadError("invalid_input", f"지원하지 않는 형식입니다({ext or '확장자 없음'}). 이미지·PDF·텍스트만 가능합니다.")
