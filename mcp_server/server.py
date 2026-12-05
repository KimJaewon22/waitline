"""MCP 서버 진입점. 실행: python -m mcp_server.server

계약(contracts.tool_specs)의 모든 도구를 각 모듈 핸들러에 연결해 등록한다.
MCP SDK(`mcp` 패키지, Python 3.10+)는 서버를 실제로 띄울 때만 import 한다.

빌더 배포(B-1·B-3): 기본은 Streamable HTTP(0.0.0.0:$PORT/mcp, stateless·JSON 응답).
DB 가 비어 있으면 시드를 넣고, 대기 작업 스케줄러를 같은 프로세스의 백그라운드 스레드로 띄운다.
로컬 stdio 디버깅은 MCP_TRANSPORT=stdio.
"""
from __future__ import annotations

import logging
import os
from typing import Callable, Dict

from contracts.tool_specs import TOOL_SPECS

from .builder_tools import HANDLERS as BUILDER, with_actor_override
from .calc.tools import HANDLERS as CALC
from .chat.tools import HANDLERS as CHAT
from .extract.tools import HANDLERS as EXTRACT
from .pending import placeholders
from .store.tools import HANDLERS as STORE


def all_handlers() -> Dict[str, Callable]:
    handlers: Dict[str, Callable] = {}
    for part in (EXTRACT, STORE, CALC, CHAT):
        dup = handlers.keys() & part.keys()
        if dup:
            raise RuntimeError(f"도구 이름 중복: {dup}")
        handlers.update(part)
    # 빌더 도구(get_context 등)는 pending.py 의 '준비 중' 자리를 대신한다 (placeholders 는 이미 있는 이름을 건너뜀)
    dup = handlers.keys() & BUILDER.keys()
    if dup:
        raise RuntimeError(f"도구 이름 중복: {dup}")
    handlers.update(BUILDER)
    handlers.update(placeholders(handlers))  # 구현 전인 새 도구는 "준비 중" 응답
    missing = {t.name for t in TOOL_SPECS} - handlers.keys()
    if missing:
        raise RuntimeError(f"핸들러 없는 도구: {missing}")
    return handlers


def build_server(*, use_store: bool = True, **fastmcp_kwargs):
    """fastmcp_kwargs 는 FastMCP(...) 생성자로 그대로 넘긴다 (host·port·stateless_http 등).

    host 는 반드시 생성 시점에 넘겨야 한다. mcp 1.30.0 은 생성 시 host 가 127.0.0.1·localhost 면
    Host 헤더를 localhost 로만 허용하는 보호를 켜고, 나중에 settings.host 를 바꿔도 보호가 남는다.
    """
    from mcp.server.fastmcp import FastMCP  # 지연 import
    from .store import db

    db.init_db()
    if use_store:
        db.install_calc_data_source()
    else:
        from .calc.data import set_data_source
        set_data_source(None)

    mcp = FastMCP("reservation-wait-agent", **fastmcp_kwargs)
    handlers = all_handlers()
    for spec in TOOL_SPECS:
        if not spec.exposed:  # 내부용·숨김 도구는 빌더에 노출하지 않는다
            continue
        fn = with_actor_override(handlers[spec.name])  # BUILDER_ACTOR_ID 가 있으면 actor_id 를 서버가 덮어쓴다

        def make(fn=fn, spec=spec):
            def tool(args):
                return fn(args)
            # from __future__ import annotations 가 켜져 있어 문자열 어노테이션은 FastMCP 가 풀지 못한다.
            # 모델 클래스를 직접 붙인다.
            tool.__annotations__ = {"args": spec.input_model, "return": spec.output_model}
            tool.__name__ = spec.name
            tool.__doc__ = spec.description
            return tool

        mcp.tool(name=spec.name, description=spec.description)(make())
    return mcp


log = logging.getLogger(__name__)

DEFAULT_SEED_SCENARIO = "4.1"  # 기획서 4.1(1): 처음 접속하면 R01 없는 예약 4건이 불러와진다


def seed_if_empty(scenario: str | None = None) -> bool:
    """DB 에 사용자가 하나도 없으면(새 컨테이너·빈 볼륨) 시드를 넣는다. 넣었으면 True.

    이미 데이터가 있으면 건드리지 않는다. 심사 중 재시작으로 심사위원이 만든 상태를 지우지 않기 위해서다.
    """
    from contracts import seed
    from .chat.service import DemoState
    from .store import db

    if not db.is_empty():
        return False
    scenario = scenario or os.getenv("SEED_SCENARIO", DEFAULT_SEED_SCENARIO)
    rows = seed.scenario_reservations(scenario)  # 알 수 없는 값이면 ValueError 로 시작을 멈춘다
    db.reset_to_seed()  # 테스트 기준 시각(12/10 16:00)도 함께 저장된다
    DemoState._apply_scenario_to_db(rows)
    log.info("빈 DB 에 시드를 넣었습니다: 초기 상태 %s, 예약 %d건", scenario, len(rows))
    return True


def serve() -> None:
    """빌더 컨테이너용 실행 진입점."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    transport = os.getenv("MCP_TRANSPORT", "streamable-http")
    if transport not in ("streamable-http", "stdio"):
        raise SystemExit(f"MCP_TRANSPORT 는 streamable-http 또는 stdio 여야 합니다: {transport}")
    if os.getenv("BE_STORE_MODE") != "team":
        log.warning("BE_STORE_MODE=team 이 아닙니다. 초안 저장·심사용 테스트 도구가 DB 를 쓰지 않습니다.")

    if transport == "stdio":
        server = build_server()
    else:
        server = build_server(host="0.0.0.0", port=int(os.getenv("PORT", "8000")),
                              stateless_http=True, json_response=True)
        _add_health_route(server)
    if os.getenv("MCP_DEBUG_TOOL") == "1":  # R1 전용 진단 도구. R2 전에 코드째 삭제한다
        from .debug_tool import register as register_debug_tool
        register_debug_tool(server)
        log.warning("R1 진단 도구 debug_request_info 가 켜져 있습니다. R2 전에 반드시 제거하세요.")

    from .store import scheduler
    seed_if_empty()
    scheduler.sync_clock()  # DB 에 저장된 테스트 시각(없으면 실제 시각)을 이 프로세스의 clock 에 적용
    if os.getenv("SCHEDULER_ENABLED", "1") != "0":
        scheduler.start_in_background()
    server.run(transport=transport)


def _add_health_route(server) -> None:
    """GET /health: 컨테이너·DB 상태 확인용 (심사 기간 일일 점검). 비밀값은 내보내지 않는다."""
    from starlette.responses import JSONResponse
    from contracts import clock
    from .store import db

    @server.custom_route("/health", methods=["GET"])
    async def health(_request):
        try:
            counts = db.counts()
        except Exception:  # DB 를 못 읽어도 응답은 한다
            return JSONResponse({"ok": False, "error": "db"}, status_code=503)
        return JSONResponse({"ok": True, "now": clock.now().isoformat(), **counts})


if __name__ == "__main__":
    serve()
