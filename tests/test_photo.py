from pathlib import Path

import pytest
from PIL import Image

from docprep.photo import cm_to_px, convert_photo


def make_image(path: Path, size=(2000, 3000), color=(120, 160, 200)) -> Path:
    """테스트용 가짜 사진을 만든다 (용량이 크도록 노이즈 포함)."""
    img = Image.effect_noise(size, 60).convert("RGB")
    img = Image.blend(img, Image.new("RGB", size, color), 0.5)
    img.save(path, "PNG")
    return path


def test_cm_to_px():
    assert cm_to_px(3) == 354
    assert cm_to_px(4) == 472


def test_convert_to_3x4_under_300kb(tmp_path):
    src = make_image(tmp_path / "민지사진.png")
    result = convert_photo(str(src), str(tmp_path / "out.jpg"), 3, 4, max_kb=300)

    assert (result.width_px, result.height_px) == (354, 472)
    assert result.size_kb <= 300
    with Image.open(result.output_path) as img:
        assert img.format == "JPEG"
        assert img.size == (354, 472)


def test_same_input_gives_same_result(tmp_path):
    """재실행 일관성: 같은 입력이면 결과가 완전히 같아야 한다."""
    src = make_image(tmp_path / "a.png")
    r1 = convert_photo(str(src), str(tmp_path / "1.jpg"), 3, 4, max_kb=300)
    r2 = convert_photo(str(src), str(tmp_path / "2.jpg"), 3, 4, max_kb=300)

    assert (r1.size_kb, r1.quality) == (r2.size_kb, r2.quality)
    assert Path(r1.output_path).read_bytes() == Path(r2.output_path).read_bytes()


def test_impossible_size_limit_raises(tmp_path):
    src = make_image(tmp_path / "a.png")
    with pytest.raises(ValueError):
        convert_photo(str(src), str(tmp_path / "out.jpg"), 3, 4, max_kb=1)
    assert not (tmp_path / "out.jpg").exists()  # 규격 미달 파일을 남기지 않는다
