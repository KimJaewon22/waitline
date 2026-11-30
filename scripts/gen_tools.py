"""contracts.tool_specs 로부터 파생 파일을 만든다.

  python scripts/gen_tools.py stubs   # mcp_server/*/tools.py 빈 구현 재생성 (이미 구현된 파일은 덮어쓰지 않음)
  python scripts/gen_tools.py doc     # docs/tools.md 표 재생성
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from contracts.tool_specs import TOOL_SPECS, ToolSpec  # noqa: E402

OWNERS = {"extract": "팀원1", "store": "팀원2", "calc": "팀장", "chat": "팀원3"}
MARK = "# TODO: 구현"


def render_doc() -> str:
    lines = [
        "# 도구 목록 (MCP)",
        "",
        "`contracts/tool_specs.py` 에서 자동 생성한다. 직접 고치지 말고 `python scripts/gen_tools.py doc` 로 갱신한다.",
        "",
        "공통 규칙",
        "- 모든 입력에 `actor_id`(호출 사용자)가 필수이며, 권한 검사는 도구 안에서 코드로 한다 (T26).",
        "- 업체 API 로 실제 취소·결제를 호출하는 도구는 없다 (T25).",
        "- `dedupe_key`: 예약(`Reservation.dedupe_key`)·대기 작업·알림에 적용. 같은 키는 새로 만들지 않고 `deduplicated=true` 로 답한다.",
        "",
        "| 도구 | 영역 | 입력 | 출력 | 담당 | 관련 T번호 |",
        "|---|---|---|---|---|---|",
    ]
    for t in TOOL_SPECS:
        ins = ", ".join(f"{n}{'' if f.is_required() else '?'}" for n, f in t.input_model.model_fields.items()
                        if n not in ("actor_id", "room_id"))
        outs = ", ".join(n for n in t.output_model.model_fields if n not in ("ok", "error", "error_code", "deduplicated", "record"))
        lines.append(f"| `{t.name}` | {t.area.value} | {t.input_model.__name__}: {ins or '(공통만)'} | "
                     f"{t.output_model.__name__}: {outs or '(공통만)'} | {OWNERS[t.owner]} | {', '.join(t.tests)} |")
    lines += ["", "입력 필드 뒤 `?` 는 선택값. 모든 입력에는 공통으로 `actor_id`, `room_id?` 가 있다.", ""]
    return "\n".join(lines)


def render_stub(owner: str, specs: List[ToolSpec]) -> str:
    models = sorted({t.input_model.__name__ for t in specs} | {t.output_model.__name__ for t in specs})
    out = [f'"""{owner} 도구 묶음 (담당: {OWNERS[owner]}). 시그니처는 contracts/tool_specs.py 를 따른다. 구현은 TODO."""',
           "from __future__ import annotations", "", "from contracts.tool_specs import ("]
    out += [f"    {m}," for m in models] + [")", "", ""]
    for t in specs:
        out += [f"def {t.name}(args: {t.input_model.__name__}) -> {t.output_model.__name__}:",
                f'    """{t.description}  (관련: {", ".join(t.tests)})"""',
                f"    {MARK} — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것",
                f'    raise NotImplementedError("{t.name}")', "", ""]
    out += ["HANDLERS = {"] + [f'    "{t.name}": {t.name},' for t in specs] + ["}", ""]
    return "\n".join(out)


def main(mode: str) -> None:
    if mode == "doc":
        (ROOT / "docs" / "tools.md").write_text(render_doc(), encoding="utf8")
    elif mode == "stubs":
        by: Dict[str, List[ToolSpec]] = {}
        for t in TOOL_SPECS:
            by.setdefault(t.owner, []).append(t)
        for owner, specs in by.items():
            path = ROOT / "mcp_server" / owner / "tools.py"
            if path.exists() and MARK not in path.read_text(encoding="utf8"):
                print(f"skip (구현됨): {path}")
                continue
            path.write_text(render_stub(owner, specs), encoding="utf8")
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")
