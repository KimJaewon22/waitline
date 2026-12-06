"""MCP 서버 진입점. 실행: python -m mcp_server.server

계약(contracts.tool_specs)의 모든 도구를 각 모듈 핸들러에 연결해 등록한다.
MCP SDK(`mcp` 패키지, Python 3.10+)는 서버를 실제로 띄울 때만 import 한다.

빌더 배포(B-1·B-3): 기본은 Streamable HTTP(0.0.0.0:8000/mcp, stateless·JSON 응답).
포트는 MCP_PORT(기본 8000)만 본다. PORT 는 플랫폼이 넣을 수 있는 이름이라 따르지 않는다(R1 반려 대응).
DB_PATH 에 쓸 수 없으면(비 root 실행·읽기 전용 파일 시스템) 쓸 수 있는 임시 폴더로 옮겨 시작한다.
DB 가 비어 있으면 시드를 넣고, 대기 작업 스케줄러를 같은 프로세스의 백그라운드 스레드로 띄운다.
로컬 stdio 디버깅은 MCP_TRANSPORT=stdio.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Callable, Dict

from contracts.tool_specs import TOOL_SPECS

from .builder_tools import HANDLERS as BUILDER, with_actor_override
from .calc.tools import HANDLERS as CALC
from .chat.tools import HANDLERS as CHAT
from .extract.tools import HANDLERS as EXTRACT
from . import request_log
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


def _annotations(spec):
    """tools/list 의 annotations. 힌트일 뿐이며 권한 검사·동의 절차는 핸들러가 그대로 한다."""
    from mcp.types import ToolAnnotations
    if spec.read_only is None:
        raise RuntimeError(f"공개 도구에 읽기/쓰기 구분이 없다: {spec.name}")
    return ToolAnnotations(title=spec.title or spec.name, readOnlyHint=spec.read_only,
                           destructiveHint=bool(spec.destructive))  # 미지정이면 MCP 기본값이 true 라 명시한다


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
        if not spec.exposed:  # 내부용·심사용 테스트 도구는 배포 서버에 등록하지 않는다(호출도 불가)
            continue
        fn = with_actor_override(handlers[spec.name])  # BUILDER_ACTOR_ID 가 있으면 actor_id 를 서버가 덮어쓴다

        def make(fn=fn, spec=spec):
            def tool(args):
                request_log.log_tool_call(spec.name)  # 세션·사용자 정보 진단 로그(값은 지문만, 인자는 남기지 않음)
                return fn(args)
            # from __future__ import annotations 가 켜져 있어 문자열 어노테이션은 FastMCP 가 풀지 못한다.
            # 모델 클래스를 직접 붙인다.
            tool.__annotations__ = {"args": spec.input_model, "return": spec.output_model}
            tool.__name__ = spec.name
            tool.__doc__ = spec.description
            return tool

        mcp.tool(name=spec.name, title=spec.title or spec.name, description=spec.description,
                 annotations=_annotations(spec))(make())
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


DEFAULT_PORT = 8000  # 빌더 등록 창의 "컨테이너 포트"와 같아야 한다


def listen_port() -> int:
    """대기 포트. MCP_PORT 만 따르고, 없거나 잘못되면 8000.

    빌더는 PORT 를 금지 이름으로 두고 직접 넣을 수 있다(8080 은 플랫폼 예약). 그 값을 따르면
    등록한 8000 과 어긋나 도구 목록을 못 읽으므로 PORT 는 보지 않는다.
    """
    raw = os.getenv("MCP_PORT", "").strip()
    port = DEFAULT_PORT
    if raw:
        try:
            port = int(raw)
        except ValueError:
            log.warning("MCP_PORT 값이 숫자가 아니어서 %d 을 씁니다.", DEFAULT_PORT)
    if os.getenv("PORT") and os.getenv("PORT") != str(port):
        log.info("플랫폼 PORT=%s 는 쓰지 않고 %d 에서 대기합니다.", os.getenv("PORT"), port)
    return port


# 읽기 전용 파일 시스템이어도 Docker 는 /dev/shm 을 tmpfs 로 붙인다 (리눅스 컨테이너에서만 후보)
SHM_DB_PATH = Path("/dev/shm/waitline/data.db") if os.name == "posix" else None


def _writable_sqlite(path: Path) -> bool:
    """path 에 SQLite 파일을 만들고 쓸 수 있으면 True. 확인용 테이블은 남기지 않는다."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=5)
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS _write_probe (x INTEGER)")
            conn.execute("DROP TABLE _write_probe")
            conn.commit()
        finally:
            conn.close()
        return True
    except (OSError, sqlite3.Error):
        return False


def resolve_db_path() -> str:
    """DB_PATH 에 쓸 수 있으면 그대로, 아니면 쓸 수 있는 임시 위치로 바꿔 DB_PATH 에 반영한다.

    빌더가 비 root 사용자나 읽기 전용 파일 시스템으로 컨테이너를 띄우면 /app/var 에 쓸 수 없어
    시작하자마자 종료됐다(R1 반려). 볼륨이 없어 어차피 재배포마다 초기화되므로 임시 위치로 충분하다.
    """
    wanted = Path(os.getenv("DB_PATH") or "data.db")
    candidates = [wanted]
    try:
        candidates.append(Path(tempfile.gettempdir()) / "waitline" / "data.db")
    except OSError:  # 쓸 수 있는 임시 폴더가 하나도 없으면 gettempdir() 자체가 예외를 낸다
        pass
    if SHM_DB_PATH is not None:
        candidates.append(SHM_DB_PATH)
    try:
        candidates.append(Path.home() / ".waitline" / "data.db")
    except (KeyError, RuntimeError):  # 홈 디렉터리가 없는 UID
        pass
    for path in candidates:
        if _writable_sqlite(path):
            if path != wanted:
                log.warning("DB_PATH=%s 에 쓸 수 없어 %s 를 씁니다 (재시작하면 초기화될 수 있음).", wanted, path)
            os.environ["DB_PATH"] = str(path)
            return str(path)
    log.error("쓸 수 있는 DB 위치를 찾지 못했습니다. DB_PATH=%s 로 시도합니다.", wanted)
    return str(wanted)


def serve() -> None:
    """빌더 컨테이너용 실행 진입점."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    transport = os.getenv("MCP_TRANSPORT", "streamable-http")
    if transport not in ("streamable-http", "stdio"):
        raise SystemExit(f"MCP_TRANSPORT 는 streamable-http 또는 stdio 여야 합니다: {transport}")
    if os.getenv("BE_STORE_MODE") != "team":
        log.warning("BE_STORE_MODE=team 이 아닙니다. 초안 저장·심사용 테스트 도구가 DB 를 쓰지 않습니다.")

    resolve_db_path()  # build_server() 의 init_db() 가 DB_PATH 를 읽기 전에 정한다
    if transport == "stdio":
        server = build_server()
    else:
        server = build_server(host="0.0.0.0", port=listen_port(),
                              stateless_http=True, json_response=True)
        _add_health_route(server)
    if os.getenv("MCP_DEBUG_TOOL"):  # 진단 도구는 삭제됐다. 예전 설정이 남아 있어도 아무 도구도 켜지지 않는다
        log.warning("MCP_DEBUG_TOOL 은 더 이상 쓰이지 않습니다. 진단 도구는 등록되지 않습니다.")

    from .store import scheduler
    seed_if_empty()
    scheduler.sync_clock()  # DB 에 저장된 테스트 시각(없으면 실제 시각)을 이 프로세스의 clock 에 적용
    if os.getenv("SCHEDULER_ENABLED", "1") != "0":
        scheduler.start_in_background()
    server.run(transport=transport)


def _add_health_route(server) -> None:
    """GET /health: 컨테이너·DB 상태 확인용 (심사 기간 일일 점검). 비밀값은 내보내지 않는다.

    ?requests=1 이면 최근 도구 호출의 세션·사용자 정보 요약(request_log.summary)을 붙인다.
    """
    from starlette.responses import JSONResponse
    from contracts import clock
    from .store import db

    @server.custom_route("/health", methods=["GET"])
    async def health(request):
        try:
            counts = db.counts()
        except Exception:  # DB 를 못 읽어도 응답은 한다
            return JSONResponse({"ok": False, "error": "db"}, status_code=503)
        body = {"ok": True, "now": clock.now().isoformat(), **counts}
        if request.query_params.get("requests") == "1":  # B-4·P0-4 진단 요약 (지문·개수만, 원문 없음)
            body["requests"] = request_log.summary()
        return JSONResponse(body)


if __name__ == "__main__":
    serve()
