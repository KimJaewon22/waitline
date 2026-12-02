"""이미지 판독 백엔드(vision.py). 실제 외부 API 는 부르지 않고 HTTP 응답을 흉내 낸다."""
import io
import json
import os
from pathlib import Path

import pytest

from contracts import seed
from contracts.tool_specs import ExtractIn
from mcp_server.extract import reader, vision
from mcp_server.extract.tools import extract_reservation

ROOT = Path(__file__).resolve().parents[1]
PNG = ROOT / "testdata" / "R01" / "confirmation.png"
TRANSCRIPT = (ROOT / "tests" / "extract_samples" / "png_confirmation.txt").read_text(encoding="utf-8")

RESPONSES = {
    "openai": {"choices": [{"message": {"content": "```\n" + TRANSCRIPT + "\n```"}}]},
    "anthropic": {"content": [{"type": "text", "text": TRANSCRIPT}]},
    "gemini": {"candidates": [{"content": {"parts": [{"text": TRANSCRIPT}]}}]},
}


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture
def fake_http(monkeypatch, tmp_path):
    monkeypatch.setenv("EXTRACT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("EXTRACT_ALLOWED_DIRS", str(ROOT))
    calls = []

    def fake_urlopen(req, timeout):
        body = json.loads(req.data)
        calls.append({"url": req.full_url, "headers": {k.lower(): v for k, v in req.header_items()}, "body": body})
        provider = next(p for p in RESPONSES if p in req.full_url or (p == "gemini" and "googleapis" in req.full_url))
        return _Resp(json.dumps(RESPONSES[provider]).encode())

    monkeypatch.setattr(vision, "urlopen", fake_urlopen)
    yield calls
    reader.set_transcriber(None)


def _env(provider):
    return {"EXTRACT_VISION_PROVIDER": provider, "EXTRACT_VISION_MODEL": "test-model", "LLM_API_KEY": "sk-test"}


@pytest.mark.parametrize("missing", ["EXTRACT_VISION_PROVIDER", "EXTRACT_VISION_MODEL", "LLM_API_KEY"])
def test_not_connected_unless_all_settings_present(missing):
    env = _env("openai")
    env[missing] = ""
    assert vision.install_from_env(env) is None


def test_unknown_provider_is_not_connected():
    assert vision.install_from_env({**_env("openai"), "EXTRACT_VISION_PROVIDER": "someone"}) is None


@pytest.mark.parametrize("provider", ["openai", "anthropic", "gemini"])
def test_image_confirmation_matches_seed_and_is_cached(fake_http, provider):
    assert vision.install_from_env(_env(provider)) == f"{provider}-test-model"
    out = extract_reservation(ExtractIn(actor_id=seed.USER, file_path=str(PNG)))
    d = out.reservation_draft
    assert out.ok and out.missing_fields == []
    assert (d.name, d.use_date, d.use_end_date, d.party_size, d.amount_krw) == (
        seed.R01.name, seed.R01.use_date, seed.R01.use_end_date, seed.R01.party_size, seed.R01.amount_krw)
    assert [(t.deadline, t.fee_krw) for t in d.policy.cancel] == [(t.deadline, t.fee_krw) for t in seed.R01.policy.cancel]
    assert d.policy.add_person == seed.R01.policy.add_person

    call = fake_http[0]
    assert call["url"].startswith("https://")
    sent = json.dumps(call["body"], ensure_ascii=False)
    assert reader.TRANSCRIBE_PROMPT in sent and "sk-test" not in sent  # 키는 본문이 아니라 헤더로만
    assert "sk-test" in json.dumps(call["headers"])
    assert call["body"].get("temperature", call["body"].get("generationConfig", {}).get("temperature")) == 0

    # 같은 이미지를 다시 올리면 외부 호출 없이 캐시된 전사 글자를 쓴다 → 같은 결과
    again = extract_reservation(ExtractIn(actor_id=seed.USER, file_path=str(PNG)))
    assert len(fake_http) == 1 and again.reservation_draft.dedupe_key == d.dedupe_key


def test_api_failure_is_reported_not_guessed(fake_http, monkeypatch):
    vision.install_from_env(_env("openai"))

    def broken(req, timeout):
        raise OSError("network down")

    monkeypatch.setattr(vision, "urlopen", broken)
    out = extract_reservation(ExtractIn(actor_id=seed.USER, file_path=str(PNG)))
    assert out.ok is False and out.reservation_draft is None and out.error_code.value == "tool_failure"
    cache = Path(os.environ["EXTRACT_CACHE_DIR"])
    assert not cache.exists() or not any(cache.iterdir())  # 실패는 캐시하지 않는다
