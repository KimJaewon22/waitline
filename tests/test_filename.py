import pytest

from docprep.filename import build_filename, copy_with_new_name

PATTERN = "{학번}_{이름}_{서류명}"
VALUES = {"학번": "32201234", "이름": "김민지", "서류명": "증명사진"}


def test_build_filename():
    assert build_filename(PATTERN, VALUES, ".JPG") == "32201234_김민지_증명사진.jpg"


def test_extension_without_dot():
    assert build_filename(PATTERN, VALUES, "pdf") == "32201234_김민지_증명사진.pdf"


def test_missing_value_raises():
    with pytest.raises(ValueError, match="이름"):
        build_filename(PATTERN, {"학번": "32201234", "서류명": "증명사진"}, ".jpg")


def test_forbidden_characters_removed():
    values = {**VALUES, "서류명": "재학/증명서?"}
    assert build_filename(PATTERN, values, ".pdf") == "32201234_김민지_재학증명서.pdf"


def test_copy_keeps_original(tmp_path):
    src = tmp_path / "민지사진.jpg"
    src.write_bytes(b"fake image")
    dest = copy_with_new_name(str(src), str(tmp_path / "out"), PATTERN, VALUES)

    assert src.exists()  # 원본은 그대로
    assert dest.endswith("32201234_김민지_증명사진.jpg")
