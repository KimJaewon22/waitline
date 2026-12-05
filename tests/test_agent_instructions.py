"""빌더 Agent 지시문(agent/*.md)과 노출 도구 목록이 어긋나지 않는지 확인한다.

지시문에 없는 도구를 쓰라고 하거나, 숨긴 도구를 쓰라고 하면 빌더 모델이 실패한다.
"""
import re
from pathlib import Path

from contracts.tool_specs import TOOL_SPECS

ROOT = Path(__file__).resolve().parents[1]
PROMPT = (ROOT / "agent" / "system_prompt.md").read_text(encoding="utf-8")
RULES = (ROOT / "agent" / "tool_rules.md").read_text(encoding="utf-8")
EXPOSED = {s.name for s in TOOL_SPECS if s.exposed}
ALL = {s.name for s in TOOL_SPECS}


def _mentioned(text):
    return {w for w in re.findall(r"`([a-z_]+)`", text) if w in ALL or "_" in w and w.split("(")[0] in ALL}


def test_no_todo_left():
    assert "TODO" not in PROMPT and "TODO" not in RULES


def test_instructions_only_name_exposed_tools():
    hidden = (_mentioned(PROMPT) | _mentioned(RULES)) - EXPOSED
    assert hidden == set(), f"숨긴 도구를 지시문이 부른다: {hidden}"


def test_every_exposed_tool_has_a_rule():
    missing = EXPOSED - _mentioned(RULES)
    assert missing == set(), f"지시문에 언제 쓰는지 없는 노출 도구: {missing}"


def test_exposed_descriptions_say_when_to_use():
    short = [s.name for s in TOOL_SPECS if s.exposed and len(s.description) < 40]
    assert short == [], f"설명이 너무 짧다(언제 쓰는지·무엇을 돌려주는지): {short}"


def test_test_tools_are_labelled():
    for s in TOOL_SPECS:
        if s.name.startswith("test_"):
            assert s.description.startswith("[심사용 테스트 기능]"), s.name
