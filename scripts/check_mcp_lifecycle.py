"""B-10 실제 HTTP/스케줄러/재시작 검증. 반드시 격리된 테스트 서버에만 사용한다.

exercise는 SEED_SCENARIO=5.x 로 새로 띄운 빈 DB 의 격리 서버를 전제로 한다(테스트 도구는 MCP 로 노출되지 않는다).
--db-path 로 서버의 DB 파일을 알려 주면 저장된 테스트 시각만 해제하고 실제 1분을 기다린다.
서버/컨테이너를 재시작한 뒤 verify-persistence로 저장 결과를 다시 비교한다.
예: python -m scripts.check_mcp_lifecycle exercise --test-instance --url http://127.0.0.1:8000
    python -m scripts.check_mcp_lifecycle verify-persistence --test-instance --url http://127.0.0.1:8000
"""
from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timedelta
from pathlib import Path

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from .check_mcp_http import _payload


async def run(args) -> None:
    url = args.url.rstrip("/")
    if not url.endswith("/mcp"):
        url += "/mcp"
    async with streamablehttp_client(url) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()

            async def call(name, **fields):
                result = await session.call_tool(name, {"args": {"actor_id": "u_user", **fields}})
                body = _payload(result)
                if result.isError or not isinstance(body, dict) or body.get("ok") is not True:
                    raise RuntimeError(f"{name}: 도구 호출 실패")
                return body

            if args.phase == "exercise":
                original = (await call("get_reservation", reservation_id="R01"))["reservation"]
                moved = (await call("move_reservation", reservation_id="R01", to_room_id="G01"))["reservation"]
                for field in ("id", "source", "policy", "trip_id"):
                    assert moved[field] == original[field], f"move changed {field}"
                repeat = await call("move_reservation", reservation_id="R01", to_room_id="G01")
                assert repeat["deduplicated"] and repeat["reservation"] == moved
                all_rows = (await call("list_reservations"))["reservations"]
                assert len(all_rows) == 5
                print("[통과] 실제 HTTP 예약 이동·원본/조건 유지·중복 방지·전체 5건", flush=True)

                # Disable the test clock through the actual MCP tool. Polling list_wait_tasks
                # does not tick the scheduler; only the server's background thread can finish it.
                from mcp_server.store import db  # 서버와 같은 DB 파일의 테스트 시각만 해제한다 (MCP 도구 없음)
                db.init_db(str(args.db_path))
                db.save_clock_override(None)
                context = await call("get_context")
                assert context["is_test_clock"] is False
                due = datetime.fromisoformat(context["now"]) + timedelta(minutes=1)
                fields = dict(room_id="G01", reservation_id="R02", target_user_id="u_minsu", check_at=due.isoformat())
                created = await call("create_wait_task", **fields)
                task_id = created["tasks"][0]["id"]
                repeated = await call("create_wait_task", **fields)
                assert repeated["deduplicated"] and repeated["tasks"][0]["id"] == task_id
                print("[진행] 서버 백그라운드 스케줄러의 실제 1분 후 실행 확인", flush=True)
                until = asyncio.get_running_loop().time() + 80
                task = None
                while asyncio.get_running_loop().time() < until:
                    rows = (await call("list_wait_tasks", room_id="G01"))["tasks"]
                    task = next(t for t in rows if t["id"] == task_id)
                    if task["status"] == "done":
                        current = await call("get_context")
                        assert datetime.fromisoformat(current["now"]) >= due
                        break
                    assert task["status"] == "pending", task["status"]
                    await asyncio.sleep(1)
                else:
                    raise AssertionError("실제 스케줄러가 제한 시간 안에 실행되지 않음")
                state = {"reservation": moved, "task": task, "reservation_count": 5}
                args.state_file.parent.mkdir(parents=True, exist_ok=True)
                args.state_file.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
                print("[통과] 실제 1분 스케줄러 실행 및 대기 작업 중복 방지", flush=True)
            else:
                state = json.loads(args.state_file.read_text(encoding="utf-8"))
                current = (await call("get_reservation", reservation_id="R01"))["reservation"]
                assert current == state["reservation"], "재시작 후 예약 상태가 달라짐"
                assert len((await call("list_reservations"))["reservations"]) == state["reservation_count"]
                task_id = state["task"]["id"]
                rows = (await call("list_wait_tasks", room_id="G01"))["tasks"]
                matching = [t for t in rows if t["id"] == task_id]
                assert len(matching) == 1 and matching[0] == state["task"]
                print("[통과] 재시작 후 예약 위치·원본·조건·대기 작업 유지, 중복 없음", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("exercise", "verify-persistence"))
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--test-instance", action="store_true", required=True,
                        help="테스트 DB 초기화를 허용한 격리 서버임을 명시")
    parser.add_argument("--db-path", type=Path, required=True, help="격리 서버가 쓰는 DB 파일 (exercise 에서 테스트 시각 해제용)")
    parser.add_argument("--state-file", type=Path, default=Path("output/mcp-lifecycle.json"))
    args = parser.parse_args()
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
