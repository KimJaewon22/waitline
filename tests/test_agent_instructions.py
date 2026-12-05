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


# ── 저장 동의 분리 (문구 일관성 검사) ───────────────────────────────────────────────
# 아래 검사는 지시문·도구 설명 문구가 서로 모순되지 않는지 확인할 뿐이다.
# 실제 LLM 이 도구를 어떻게 고르는지는 검증하지 않는다 (빌더에서만 확인 가능).
SPEC = {s.name: s.description for s in TOOL_SPECS}
SAVE_WORDS = ("저장해", "저장을 시", "저장을 요청", "저장 요청", "저장을 분명히", "시켰", "시킬")


def _lines_with(text, needle):
    return [ln for ln in text.splitlines() if needle in ln]


def test_ready_to_save_never_triggers_save_by_itself():
    """`ready_to_save` 는 저장 가능 표시일 뿐 — 같은 문장에서 저장 호출을 이어 붙이면 안 된다."""
    for name, text in (("system_prompt", PROMPT), ("tool_rules", RULES), ("complete_draft", SPEC["complete_draft"])):
        for ln in _lines_with(text, "ready_to_save"):
            if "save_reservation" in ln:
                assert any(w in ln for w in SAVE_WORDS) or "않" in ln, f"{name}: 동의 없는 저장 연결 → {ln.strip()[:80]}"


def test_every_save_reservation_rule_row_needs_an_explicit_request():
    for ln in _lines_with(RULES, "★`save_reservation`"):
        assert any(w in ln for w in SAVE_WORDS), f"저장 요청 조건이 없는 호출 순서: {ln.strip()[:80]}"


def test_extract_and_complete_do_not_lead_to_automatic_save():
    assert "없어도 저장은 사용자가 시킬 때" in SPEC["extract_reservation"]
    assert "저장 동의가 아니다" in SPEC["complete_draft"]
    assert "저장 동의가 아니다" in PROMPT and "저장할까요?" in PROMPT


def test_confirming_transcribed_values_is_not_consent_to_save():
    assert "confirm_fields" in PROMPT and "confirm_fields" in RULES
    assert "확인 답은 저장 동의가 아님" in RULES


def test_first_get_context_call_does_not_ask_for_its_own_output():
    """get_context 의 actor_id 를 get_context 응답에서 가져오라는 순환 지시가 없어야 한다."""
    assert "자리표시" in PROMPT and "자리표시" in RULES and "자리표시" in SPEC["get_context"]
    for text in (PROMPT, RULES):
        for ln in _lines_with(text, "actor_id"):
            if "get_context" in ln and "actor.id" in ln:
                assert "첫" in ln or "이후" in ln, f"첫 호출의 순환 지시: {ln.strip()[:80]}"
