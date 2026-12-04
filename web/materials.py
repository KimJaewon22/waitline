"""시연 자료 내려받기와 첨부. 추출기 연동 전에는 동봉 자료와의 바이트 대조만 한다."""
from pathlib import Path
from tempfile import TemporaryDirectory

from contracts.execution_log import ExecutionRecord
from contracts.tool_specs import ExtractIn
from mcp_server.chat.service import demo
from mcp_server.extract import tools as extract
from mcp_server.extract.reader import ROOT
from .conversation import action, available
from .drafts import Draft

FIXTURES = Path(__file__).resolve().parents[1] / "testdata"
SAMPLES = {
    "R01/confirmation.png": "R01 제주 숙소 예약 이미지",
    "R01/confirmation.txt": "R01 제주 숙소 예약 텍스트",
    "R01/missing-free-cancellation-date.png": "R01 무료 취소 날짜가 가려진 이미지",
    "R01/conflicting-amount.png": "R01 결제 금액 충돌 이미지",
    "R01/cancellation-confirmation.txt": "T25 제주 숙소 취소 확인서",
    "R02/confirmation.pdf": "R02 제주 체험 예약 PDF",
    "R03/restaurant.pdf": "R03 제주 식당",
    "R04/busan-stay.pdf": "R04 부산 숙소",
    "R05/gangneung-stay.pdf": "R05 강릉 펜션",
    "R06/event.json": "R06 제주 렌터카 모의 이벤트",
}


def upload(actor, room, name, data, purpose, rid, test_mode, on_draft=None):
    if not data:
        raise ValueError("빈 파일입니다.")
    if purpose == "confirmation":
        if not rid:
            raise ValueError("어느 예약의 확인서인지 선택해 주세요.")
        action(actor, room, rid, "confirmation_evidence", evidence=data)
        return "증빙을 대조해 처리 이력에 기록했습니다."
    if purpose != "reservation":
        raise ValueError("파일의 용도를 확인해 주세요.")
    suffix = Path(name).suffix.lower()
    if suffix not in {".pdf", ".jpg", ".jpeg", ".png", ".txt"}:
        raise ValueError("예약 자료는 PNG, JPG, PDF 또는 TXT로 올려 주세요.")
    # 추출기는 허용 폴더(uploads/) 밖의 파일을 읽지 않으므로 임시 폴더도 그 아래에 둔다.
    staging = ROOT / "uploads"
    staging.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=staging) as folder:
        path = Path(folder) / ("attachment" + suffix)
        path.write_bytes(data)
        try:
            result = extract.extract_reservation(ExtractIn(actor_id=actor, room_id=room, file_path=str(path)))
        except NotImplementedError:
            result = None
    if result is not None:
        demo.log_result(actor, room, result.record)
        if not result.ok:
            raise ValueError(result.error or "예약 자료를 분석하지 못했습니다.")
        draft = result.reservation_draft
        # 추출 결과는 아직 저장되지 않은 초안이다.
        text = f"분석된 예약 초안 · {draft.name} ({draft.use_date})" if draft else "자료 보완이 필요합니다."
        if result.missing_fields:
            text += " · 확인 필요: " + ", ".join(result.missing_fields)
        elif draft is not None and not (draft.id.strip() and draft.name.strip() and draft.source.evidence.strip()):
            text += " · 예약 식별자, 이름 또는 자료 근거 보완이 필요합니다."
        elif draft is not None and demo.store_mode == "team" and on_draft is not None:
            demo.validate_room(actor, room)
            on_draft(Draft(actor, room, draft.model_copy(deep=True), data, suffix))
            text += " · 내용을 확인한 뒤 초안 저장을 누르세요."
        demo.add_text(actor, room, text, sender="assistant", source="extract_reservation")
        return text

    sample = next((key for key in SAMPLES if test_mode and (FIXTURES / key).read_bytes() == data), None)
    if sample == "R01/cancellation-confirmation.txt":
        msg = "이 파일은 취소 확인서예요. 해당 예약에서 ‘확인서 첨부’를 선택해 주세요."
    elif sample == "R01/missing-free-cancellation-date.png":
        msg = "날짜 누락 시나리오 자료입니다. 무료 취소 마감일을 확인해야 합니다."
    elif sample == "R01/conflicting-amount.png":
        msg = "금액 충돌 시나리오 자료입니다. 기존 240,000원과 자료의 250,000원이 달라요. 금액을 유지했습니다."
    elif sample:
        row = next((r for r in available(actor, room) if r["id"] == sample.split("/")[0]), None)
        if row:
            demo.add_card(actor, room, row, source="동봉 자료 대조 · 기존 테스트 예약")
        msg = "동봉 자료와 일치합니다. 이 자료는 시연용 기존 예약과 같은 내용이라 새로 등록하지 않았어요."
    else:
        msg = "이 파일은 지금 분석할 수 없어요. PDF나 텍스트 예약 확인서로 다시 올려 주세요."
    demo.log_result(actor, room, ExecutionRecord(tool="fixture_match", input_summary=sample or "동봉 자료 이외의 파일",
                                                ok=sample is not None, actor_id=actor, error=None if sample else msg))
    demo.add_text(actor, room, msg, sender="assistant", source="동봉 테스트 자료 대조")
    return msg
