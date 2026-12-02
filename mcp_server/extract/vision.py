"""이미지 확인서 전사 백엔드 (비전 LLM).

환경 변수 세 개가 모두 있을 때만 연결한다. 하나라도 없으면 연결하지 않으며, 이미지는 지금처럼
"텍스트나 PDF 로 올려 주세요" 로 거부된다 (조용히 추측하지 않음).

    EXTRACT_VISION_PROVIDER = openai | anthropic | gemini
    EXTRACT_VISION_MODEL    = 사용할 모델 이름 (팀이 정한 값)
    LLM_API_KEY             = 해당 서비스의 API 키 (.env 에만 두고 커밋하지 않는다)

전사기는 '보이는 글자만 그대로' 옮겨 적는다(reader.TRANSCRIBE_PROMPT, temperature 0).
값 해석은 parser.py 의 규칙이 하므로, 같은 전사 글자면 항상 같은 결과가 나온다.
같은 이미지는 reader 의 SHA256 캐시로 같은 전사 글자를 다시 쓴다.
외부 라이브러리 없이 표준 라이브러리(urllib)만 쓴다.
"""
from __future__ import annotations

import base64
import json
import os
import re
from typing import Callable, Dict, Optional
from urllib.request import Request, urlopen

from . import reader

TIMEOUT_SEC = 60
MAX_TOKENS = 2000


def _post(url: str, headers: Dict[str, str], body: dict) -> dict:
    req = Request(url, data=json.dumps(body).encode("utf-8"),
                  headers={"content-type": "application/json", **headers}, method="POST")
    with urlopen(req, timeout=TIMEOUT_SEC) as resp:  # noqa: S310 (고정된 https 주소만 사용)
        return json.loads(resp.read().decode("utf-8"))


def _openai(key: str, model: str, data: bytes, mime: str) -> str:
    url = "data:%s;base64,%s" % (mime, base64.b64encode(data).decode())
    out = _post("https://api.openai.com/v1/chat/completions", {"authorization": f"Bearer {key}"}, {
        "model": model, "temperature": 0, "max_tokens": MAX_TOKENS,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": reader.TRANSCRIBE_PROMPT},
            {"type": "image_url", "image_url": {"url": url}}]}]})
    return out["choices"][0]["message"]["content"] or ""


def _anthropic(key: str, model: str, data: bytes, mime: str) -> str:
    out = _post("https://api.anthropic.com/v1/messages",
                {"x-api-key": key, "anthropic-version": "2023-06-01"}, {
        "model": model, "temperature": 0, "max_tokens": MAX_TOKENS,
        "messages": [{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": mime,
                                         "data": base64.b64encode(data).decode()}},
            {"type": "text", "text": reader.TRANSCRIBE_PROMPT}]}]})
    return "".join(b.get("text", "") for b in out.get("content", []) if b.get("type") == "text")


def _gemini(key: str, model: str, data: bytes, mime: str) -> str:
    out = _post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                {"x-goog-api-key": key}, {
        "contents": [{"parts": [{"text": reader.TRANSCRIBE_PROMPT},
                                {"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode()}}]}],
        "generationConfig": {"temperature": 0, "maxOutputTokens": MAX_TOKENS}})
    parts = out["candidates"][0]["content"].get("parts", [])
    return "".join(p.get("text", "") for p in parts)


PROVIDERS: Dict[str, Callable[[str, str, bytes, str], str]] = {
    "openai": _openai, "anthropic": _anthropic, "gemini": _gemini}


def _clean(text: str) -> str:
    """모델이 ``` 로 감싸 돌려준 경우만 벗긴다. 글자 자체는 고치지 않는다."""
    m = re.fullmatch(r"\s*```[a-zA-Z]*\n(.*?)\n?```\s*", text, re.S)
    return m.group(1) if m else text


def make_transcriber(provider: str, model: str, key: str) -> reader.Transcriber:
    call = PROVIDERS[provider]
    return lambda data, mime: _clean(call(key, model, data, mime))


def install_from_env(env: Optional[Dict[str, str]] = None) -> Optional[str]:
    """환경 변수가 갖춰졌으면 전사기를 연결하고 백엔드 이름을 돌려준다. 아니면 None (연결 안 함)."""
    env = os.environ if env is None else env
    provider = (env.get("EXTRACT_VISION_PROVIDER") or "").strip().lower()
    model = (env.get("EXTRACT_VISION_MODEL") or "").strip()
    key = (env.get("LLM_API_KEY") or "").strip()
    if not (provider in PROVIDERS and model and key):
        return None
    name = re.sub(r"[^A-Za-z0-9._-]", "_", f"{provider}-{model}")  # 캐시 파일 이름에 쓰인다: 모델을 바꾸면 캐시도 새로
    reader.set_transcriber(make_transcriber(provider, model, key), name)
    return name
