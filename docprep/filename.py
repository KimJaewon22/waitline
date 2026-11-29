"""공고에서 정한 파일명 규칙대로 이름을 만들고 바꾸는 기능.

예) 규칙 "{학번}_{이름}_{서류명}", 값 {"학번": "32201234", "이름": "김민지", "서류명": "증명사진"}
    → "32201234_김민지_증명사진.jpg"
"""

import re
import shutil
from pathlib import Path

# 윈도우·맥에서 파일명에 쓸 수 없는 문자
_FORBIDDEN = re.compile(r'[\\/:*?"<>|]')
_PLACEHOLDER = re.compile(r"\{([^{}]+)\}")


def build_filename(pattern: str, values: dict, extension: str) -> str:
    """규칙의 {칸}을 값으로 채워 파일명을 만든다.

    - 규칙에 있는 칸의 값이 없으면 ValueError (빈칸으로 제출하지 않기 위해)
    - 파일명에 못 쓰는 문자는 지우고, 앞뒤 공백은 정리한다
    """
    missing = [key for key in _PLACEHOLDER.findall(pattern) if not str(values.get(key, "")).strip()]
    if missing:
        raise ValueError(f"파일명에 필요한 값이 없습니다: {', '.join(missing)}")

    name = _PLACEHOLDER.sub(lambda m: str(values[m.group(1)]).strip(), pattern)
    name = _FORBIDDEN.sub("", name).strip()

    ext = extension if extension.startswith(".") else f".{extension}"
    return f"{name}{ext.lower()}"


def copy_with_new_name(src: str, out_dir: str, pattern: str, values: dict) -> str:
    """원본은 그대로 두고, 새 이름으로 복사본을 만든다. 만든 파일 경로를 돌려준다."""
    src_path = Path(src)
    new_name = build_filename(pattern, values, src_path.suffix)
    dest = Path(out_dir) / new_name
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_path, dest)
    return str(dest)
