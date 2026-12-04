"""개인/단체방 채팅에서 기존 팀 도구를 호출하는 로컬 시연 흐름."""
import json
import os
from datetime import timedelta
from urllib.error import URLError
from urllib.request import Request, urlopen

from contracts.execution_log import ExecutionRecord
from contracts.models import ActionKind
from contracts import clock
from contracts.tool_specs import CompareOptionsIn, CostIn, LastWaitIn, OptionKind, OptionSpec
from mcp_server.calc import tools as calc
from mcp_server.calc.data import InMemoryData, get_data_source
from mcp_server.chat.service import demo


ACTION_LABELS = {
    ActionKind.GUIDE_MANAGEMENT_PAGE.value: "예약 관리 안내를 열었어요. 업체 관리 주소는 테스트 예약에 등록되어 있지 않아요.",
    ActionKind.CANCEL_INTENT.value: "취소 의사를 기록했어요. 예약 처리 상태는 그대로예요.",
    ActionKind.USER_REPORTED_DONE.value: "사용자가 취소했다고 보고했어요. 확인서 근거는 별도로 기록해요.",
    ActionKind.CONFIRMATION_EVIDENCE.value: "이 예약의 테스트 취소 확인서를 대조하고 문서 근거를 기록했어요.",
}


STATUS_LABELS = {
    "open": "마감 전", "recommended_reached": "권장 처리 시각 도달", "passed": "마감 지남",
    "keepable": "유지 가능", "wait_ok": "답변을 기다려도 됨", "reply_time_adjust": "답변 시각 조정 필요",
    "condition_unmet": "진행 조건 미충족", "missing_info": "확인 필요",
}


def available(actor, room):
    return demo.state(actor, room)["reservations"] if room else demo.overview(actor)


def select_reservation(actor, room, rid):
    for reservation in available(actor, room):
        if reservation["id"] == rid:
            return reservation
    raise PermissionError("현재 채팅에서 접근할 수 없는 예약입니다.")


def action(actor, room, rid, kind, evidence=None):
    select_reservation(actor, room, rid)
    record = demo.record_action(actor, room, rid, kind, evidence_bytes=evidence)
    notice = ACTION_LABELS[kind]
    if record.get("management_page_url"):
        notice = "예약 관리 안내를 열었어요. 안내에 표시된 업체 관리 링크를 확인하세요."
    if kind == ActionKind.CONFIRMATION_EVIDENCE and not (record.get("evidence") or {}).get("simulated"):
        notice = "제공한 확인서의 근거를 기록했어요."
    demo.add_text(actor, room, notice, sender="assistant")
    return record


def agent_reply(actor, room, text, rid, conversation_id=None, draft_id=None):
    """배포 담당자가 제공하는 HTTP 어댑터. actor와 room은 서버 세션에서만 받는다."""
    payload = {"actor_id": actor, "room_id": room, "text": text, "reservation_id": rid,
               "conversation_id": conversation_id}
    if draft_id:  # 보관 중인 초안이 있을 때만: "18시 전까지야" 같은 답이 어느 초안에 대한 것인지 정한다
        payload["draft_id"] = draft_id
    headers = {"Content-Type": "application/json"}
    token = os.getenv("BE_AGENT_TOKEN")
    if token:
        headers["Authorization"] = "Bearer " + token
    req = Request(os.environ["BE_AGENT_URL"], data=json.dumps(payload).encode(), headers=headers, method="POST")
    try:
        with urlopen(req, timeout=15) as response:
            body = json.loads(response.read(256_001))
        reply = body["text"]
        if not isinstance(reply, str) or not reply.strip() or len(reply) > 16000:
            raise ValueError("unexpected response")
    except (OSError, URLError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeError("배포 에이전트의 응답을 받을 수 없습니다. 연결 주소와 응답 형식을 확인해 주세요.") from exc
    return reply


def compare_message(args, party_size):
    """지금 취소·내일 11:00 취소·등록 인원·한 명 추가 진행을 한 응답으로 비교한다(읽기 전용)."""
    now = clock.now()
    tomorrow = (now + timedelta(days=1)).replace(hour=11, minute=0, second=0, microsecond=0)
    specs = [OptionSpec(kind=OptionKind.CANCEL_NOW), OptionSpec(kind=OptionKind.CANCEL_AT, at=tomorrow)]
    if party_size:
        specs += [OptionSpec(kind=OptionKind.KEEP_WITH_HEADCOUNT, headcount=n) for n in (party_size, party_size + 1)]
    result = calc.compare_options(CompareOptionsIn(**args, options=specs))
    return result, tomorrow


def format_options(results, tomorrow):
    lines = []
    for item in results:
        opt = item.option
        if opt.kind == OptionKind.CANCEL_NOW:
            lines.append(f"지금 취소 — 수수료 {item.fee_krw:,}원")
        elif opt.kind == OptionKind.CANCEL_AT:
            lines.append(f"내일 {opt.at:%H:%M} 취소 — 수수료 {item.fee_krw:,}원")
        else:
            per = f" (1인 {item.per_person_krw:,}원)" if item.per_person_krw is not None else ""
            lines.append(f"{opt.headcount}명 진행 — 총 {item.total_krw:,}원{per}")
    return lines


def respond(actor, room, text, rid=None, conversation_id=None, draft_id=None):
    text = text.strip()
    if not text:
        raise ValueError("메시지를 입력해 주세요.")
    rows = available(actor, room)
    selected = select_reservation(actor, room, rid) if rid else None
    demo.add_text(actor, room, text, sender="user")
    if os.getenv("BE_AGENT_URL"):
        try:
            reply = agent_reply(actor, room, text, rid, conversation_id, draft_id)
        except RuntimeError as exc:
            demo.log_result(actor, room, ExecutionRecord(tool="agent_bridge", input_summary="채팅 전송", ok=False, error=str(exc), actor_id=actor))
            demo.add_text(actor, room, str(exc), sender="assistant")
            return
        demo.log_result(actor, room, ExecutionRecord(tool="agent_bridge", input_summary="채팅 응답 수신", ok=True, actor_id=actor))
        demo.add_text(actor, room, reply, sender="assistant", source="배포 에이전트")
        return

    text_key = "".join(text.lower().split())
    if "전체예약" in text_key or text_key in {"예약목록","전체보기","예약보여줘"}:
        demo.add_text(actor, room, f"여기서 볼 수 있는 예약은 {len(rows)}건이에요.", sender="assistant")
        for row in rows:
            demo.add_card(actor, room, row, source="로컬 시연 예약")
        return
    matches = [row for row in rows if "".join(row["name"].split()) in text_key or row["id"].lower() == text_key]
    if len(matches) == 1:
        selected = matches[0]
    if len(matches) > 1 and not any(r["id"] == rid for r in matches):
        demo.add_text(actor, room, "예약이 여러 건이에요. 예약 목록에서 날짜와 업체를 보고 하나를 선택해 주세요.", sender="assistant")
        return
    if selected:
        for phrase, kind in (("취소할생각", "cancel_intent"), ("취소했어", "user_reported_done"), ("관리페이지", "guide_management_page")):
            if phrase in text_key:
                action(actor, room, selected["id"], kind)
                return
        args = dict(actor_id=actor, room_id=room, reservation_id=selected["id"])
        asks_for_calc = any(word in text_key for word in ("수수료", "취소비용", "마감", "기한", "언제까지"))
        if asks_for_calc and os.getenv("BE_STORE_MODE") == "team" and isinstance(get_data_source(), InMemoryData):
            demo.add_text(actor, room, "이 예약의 취소 규정과 기한 정보를 아직 불러오지 못했어요. 잠시 후 다시 물어봐 주세요.", sender="assistant")
            return
        if any(word in text_key for word in ("수수료","취소비용")):
            result = calc.calc_cost(CostIn(**args))
            demo.log_result(actor, room, result.record)
            msg = f"테스트 시각 기준 취소 수수료는 {result.fee_krw:,}원이에요." if result.ok else result.error
            compared, tomorrow = compare_message(args, selected.get("party_size"))
            demo.log_result(actor, room, compared.record)
            lines = format_options(compared.results, tomorrow)
            if result.ok and lines:
                msg += "\n선택지 비교\n" + "\n".join(lines)
                if not compared.ok:
                    msg += "\n확인 필요: " + (compared.error or "")
            demo.add_text(actor, room, msg, sender="assistant", source="calc_cost · compare_options")
            return
        if any(word in text_key for word in ("마감","기한","언제까지")):
            result = calc.calc_last_wait(LastWaitIn(**args))
            demo.log_result(actor, room, result.record)
            lines = []
            for decision in result.decisions:
                times = []
                if decision.last_wait_at:
                    times.append("권장 " + decision.last_wait_at.strftime("%m/%d %H:%M"))
                if decision.deadline_at:
                    times.append("마감 " + decision.deadline_at.strftime("%m/%d %H:%M"))
                # 날짜가 있어도 판정을 함께 보여준다. 판정이 빠지면 '기다려도 되는지'를 알 수 없다.
                verdict = STATUS_LABELS.get(decision.status, decision.status)
                parts = [verdict] + times
                if not times:
                    parts.append(" ".join(decision.missing_info or decision.reasoning))
                lines.append(f"{decision.label} — " + " · ".join(p for p in parts if p))
            demo.add_text(actor, room, "\n".join(lines) or result.error or "등록된 기한이 없어요.", sender="assistant", source="calc_last_wait")
            return
        if matches or text_key in {"보여줘","예약조회","상세보기", "조회"}:
            demo.add_card(actor, room, selected, source="로컬 시연 예약")
            return
    demo.add_text(actor, room, "예약 이름을 입력하거나 ‘전체 예약 보여줘’를 보내세요. 예약을 선택한 뒤 ‘취소 수수료’와 ‘언제까지 기다려?’도 확인할 수 있어요.", sender="assistant")
