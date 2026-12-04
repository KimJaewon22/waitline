"""MCP 서버 진입점. 실행: python -m mcp_server.server

계약(contracts.tool_specs)의 모든 도구를 각 모듈 핸들러에 연결해 등록한다.
MCP SDK(`mcp` 패키지, Python 3.10+)는 서버를 실제로 띄울 때만 import 한다.
"""
from __future__ import annotations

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


def build_server(*, use_store: bool = True):
    from mcp.server.fastmcp import FastMCP  # 지연 import
    from .store import db

    db.init_db()
    if use_store:
        db.install_calc_data_source()
    else:
        from .calc.data import set_data_source
        set_data_source(None)

    mcp = FastMCP("reservation-wait-agent")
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


if __name__ == "__main__":
    build_server().run()
