"""B-10 배포 검증 스크립트: 떠 있는 MCP 서버(Streamable HTTP)에 붙어 대표 호출을 확인한다.

사용:
    python -m scripts.check_mcp_http                      # http://localhost:8000
    python -m scripts.check_mcp_http https://빌더주소      # 배포본 (경로 /mcp 는 자동으로 붙인다)
    python -m scripts.check_mcp_http URL --host-check     # 다른 Host 헤더로도 거절되지 않는지 (로컬 전용)

확인 항목: GET /health, tools/list, get_context, list_reservations, calc_last_wait(R02),
lookup_travel_time(노출된 경우), debug_request_info(켜진 경우), 같은 호출 2회 결과 일치.
릴리즈(R1·R2·R3)마다 다시 돌리고 출력을 PR·릴리즈 기록에 붙인다. 토큰·비밀값은 출력하지 않는다.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

ACTOR = "u_user"
EXPECTED_DEBUG_ABSENT_AFTER_R1 = "debug_request_info"


def _payload(result: Any) -> Any:
    """CallToolResult 에서 JSON 본문을 꺼낸다."""
    if getattr(result, "structuredContent", None):
        data = result.structuredContent
        return data.get("result", data) if isinstance(data, dict) else data
    for block in result.content or []:
        text = getattr(block, "text", None)
        if text:
            try:
                return json.loads(text)
            except ValueError:
                return text
    return None


class Report:
    def __init__(self) -> None:
        self.failed = 0

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        mark = "통과" if ok else "실패"
        if not ok:
            self.failed += 1
        print(f"[{mark}] {name}" + (f" - {detail}" if detail else ""))


async def run(base: str, host_check: bool, expect_debug: str = "either") -> int:
    base = base.rstrip("/")
    mcp_url = base if base.endswith("/mcp") else base + "/mcp"
    root = mcp_url[: -len("/mcp")]
    rep = Report()

    async with httpx.AsyncClient(timeout=20) as http:
        try:
            r = await http.get(root + "/health")
            body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            rep.check("GET /health", r.status_code == 200 and body.get("ok") is True,
                      f"HTTP {r.status_code} {json.dumps(body, ensure_ascii=False)}")
        except Exception as exc:  # 빌더가 /health 를 막을 수 있으니 실패해도 계속한다
            rep.check("GET /health", False, repr(exc))

        if host_check:
            r = await http.post(mcp_url, headers={
                "Host": "builder-check.example.com", "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream"},
                content=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}))
            try:
                host_tools = r.json().get("result", {}).get("tools")
            except (ValueError, AttributeError):
                host_tools = None
            rep.check("다른 Host 헤더 허용(B-1)", r.status_code == 200 and bool(host_tools),
                      f"HTTP {r.status_code}")

    async with streamablehttp_client(mcp_url) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = {t.name for t in (await session.list_tools()).tools}
            required = {"get_context", "list_reservations", "calc_last_wait"}
            rep.check("tools/list", required <= tools, f"{len(tools)}개: {', '.join(sorted(tools))}")
            if expect_debug != "either":
                rep.check("R1 진단 도구 노출 상태", (EXPECTED_DEBUG_ABSENT_AFTER_R1 in tools) == (expect_debug == "present"),
                          f"expected={expect_debug}")

            async def call(name: str, args: dict) -> Any:
                return _payload(await session.call_tool(name, {"args": {"actor_id": ACTOR, **args}}))

            if "get_context" in tools:
                ctx = await call("get_context", {})
                rep.check("get_context", isinstance(ctx, dict) and ctx.get("ok") is True,
                          f"now={ctx.get('now') if isinstance(ctx, dict) else ctx}")

            first = await call("list_reservations", {})
            ids = [r["id"] for r in first.get("reservations", [])] if isinstance(first, dict) else []
            rep.check("list_reservations(시드)", isinstance(first, dict) and first.get("ok") is True and bool(ids),
                      f"{len(ids)}건 {ids}")
            second = await call("list_reservations", {})
            # ExecutionRecord.at changes with the real clock; compare the reservation data.
            rep.check("같은 입력 2회 예약 결과 일치", isinstance(first, dict) and isinstance(second, dict)
                      and second.get("ok") is True and first.get("reservations") == second.get("reservations"))

            last = await call("calc_last_wait", {"reservation_id": "R02"})
            rep.check("calc_last_wait(R02)", isinstance(last, dict) and last.get("ok") is True,
                      json.dumps(last, ensure_ascii=False)[:300])

            if "lookup_travel_time" in tools:
                travel = await call("lookup_travel_time", {"origin": "제주공항", "destination_reservation_id": "R03"})
                rep.check("lookup_travel_time(제주공항→R03)", isinstance(travel, dict) and travel.get("ok") is True,
                          f"{travel.get('travel_minutes') if isinstance(travel, dict) else travel}분")

            if EXPECTED_DEBUG_ABSENT_AFTER_R1 in tools:
                info = _payload(await session.call_tool(EXPECTED_DEBUG_ABSENT_AFTER_R1, {"note": "check_mcp_http"}))
                print("[참고] debug_request_info 결과 (R1 전용, R2 에서는 이 도구가 없어야 함):")
                print(json.dumps(info, ensure_ascii=False, indent=2))
            else:
                print("[참고] debug_request_info 없음 (R2 이후 정상)")

    print(f"\n결과: 실패 {rep.failed}건")
    return 1 if rep.failed else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("url", nargs="?", default="http://localhost:8000")
    parser.add_argument("--host-check", action="store_true", help="다른 Host 헤더로 tools/list 를 보내 본다")
    parser.add_argument("--expect-debug", choices=("present", "absent", "either"), default="either",
                        help="R1=present, R2/R3=absent. 노출 상태가 다르면 실패")
    args = parser.parse_args()
    sys.exit(asyncio.run(run(args.url, args.host_check, args.expect_debug)))


if __name__ == "__main__":
    main()
