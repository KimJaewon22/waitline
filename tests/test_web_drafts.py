"""Real extractor output is staged, confirmed and saved through the actor-scoped contract."""
from pathlib import Path

import pytest

from contracts import seed
from contracts.models import LocationKind
from contracts.tool_specs import CheckDuplicateOut, DuplicateStatus, ExtractOut, ReservationOut
from mcp_server.extract import tools as extract
from mcp_server.store import tools as store
from web import drafts, materials


def test_extract_then_explicitly_save_and_repeat(tmp_path, monkeypatch):
    calls, staged, rows = [], [], {}
    data = b"sample content supplied by the user"
    monkeypatch.setattr(drafts, "ROOT", tmp_path)
    monkeypatch.setattr(drafts.demo, "store_mode", "team")

    def read(args):
        path = Path(args.file_path)
        assert path.read_bytes() == data
        draft = seed.R01.model_copy(deep=True)
        draft.source.ref = str(path)
        return ExtractOut(reservation_draft=draft)

    def check(args):
        assert args.actor_id == seed.JISU and args.room_id == "G01"
        if rows:
            return CheckDuplicateOut(status=DuplicateStatus.DUPLICATE, existing_reservation_id="R01")
        return CheckDuplicateOut(status=DuplicateStatus.NEW)

    def write(args):
        assert args.reservation.owner_id == seed.JISU
        assert args.reservation.location.kind == LocationKind.ROOM and args.reservation.location.room_id == "G01"
        assert args.actor_id == seed.JISU and args.room_id == "G01" and args.expected_version == 0
        assert (tmp_path / args.reservation.source.ref).read_bytes() == data
        rows["R01"] = args.reservation
        calls.append(args)
        return ReservationOut(reservation=args.reservation)

    monkeypatch.setattr(extract, "extract_reservation", read)
    monkeypatch.setattr(store, "check_duplicate", check)
    monkeypatch.setattr(store, "save_reservation", write)
    monkeypatch.setattr(store, "get_reservation", lambda args: ReservationOut(reservation=rows[args.reservation_id]))
    materials.upload(seed.JISU, "G01", "sample.pdf", data, "reservation", None, False, staged.append)
    assert len(staged) == 1 and not calls and not (tmp_path / "output").exists()
    with pytest.raises(PermissionError):
        drafts.save(seed.USER, "G01", staged[0])
    assert "저장했습니다" in drafts.save(seed.JISU, "G01", staged[0])
    assert "이미 등록" in drafts.save(seed.JISU, "G01", staged[0])
    assert len(calls) == 1


def test_conflicting_draft_never_writes_file_or_updates_reservation(tmp_path, monkeypatch):
    monkeypatch.setattr(drafts, "ROOT", tmp_path)
    monkeypatch.setattr(drafts.demo, "store_mode", "team")
    monkeypatch.setattr(store, "check_duplicate", lambda args: CheckDuplicateOut(status=DuplicateStatus.CONFLICT))
    monkeypatch.setattr(store, "save_reservation", lambda args: pytest.fail("conflicts must not be saved"))
    draft = drafts.Draft(seed.USER, None, seed.R01.model_copy(deep=True), b"inconsistent data", ".txt")
    with pytest.raises(ValueError, match="어떤 자료가 유효한지"):
        drafts.save(seed.USER, None, draft)
    assert not (tmp_path / "output").exists()
