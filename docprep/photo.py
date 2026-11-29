"""증명사진을 공고 규격(크기·용량·형식)에 맞게 변환하는 기능.

예) 공고: "증명사진 3×4cm, 300KB 이하, JPG"
    → convert_photo("민지사진.png", "out.jpg", width_cm=3, height_cm=4, max_kb=300)

같은 입력이면 항상 같은 결과가 나오도록, 판단은 전부 코드로 정해진 규칙을 따른다.
"""

from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps

CM_PER_INCH = 2.54
DEFAULT_DPI = 300  # 인쇄용 증명사진에서 흔히 쓰는 해상도


@dataclass
class PhotoResult:
    """변환 결과. 에이전트가 사용자에게 보여 줄 정보를 담는다."""

    output_path: str
    width_px: int
    height_px: int
    size_kb: float
    quality: int  # 최종 JPG 압축 품질 (높을수록 화질 좋음)


def cm_to_px(cm: float, dpi: int = DEFAULT_DPI) -> int:
    """cm를 픽셀 수로 바꾼다. 3cm, 300dpi → 354px"""
    return round(cm / CM_PER_INCH * dpi)


def convert_photo(
    input_path: str,
    output_path: str,
    width_cm: float,
    height_cm: float,
    max_kb: float,
    dpi: int = DEFAULT_DPI,
) -> PhotoResult:
    """사진을 가로세로 비율에 맞게 가운데를 잘라내고, 크기를 맞춘 뒤,
    용량 제한 안에 들어올 때까지 JPG 품질을 낮춰 저장한다.

    용량을 끝까지 줄여도 제한을 넘으면 ValueError를 낸다.
    (몰래 규격 미달 파일을 만들지 않기 위해)
    """
    target_w, target_h = cm_to_px(width_cm, dpi), cm_to_px(height_cm, dpi)

    with Image.open(input_path) as img:
        img = ImageOps.exif_transpose(img)  # 휴대폰 사진 회전 정보 반영
        img = img.convert("RGB")  # PNG 투명 배경 등을 JPG로 저장할 수 있게
        # 비율에 맞게 가운데를 기준으로 자르고 목표 크기로 줄인다
        img = ImageOps.fit(img, (target_w, target_h), method=Image.LANCZOS)

        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)

        # 품질 95부터 5씩 낮추며 용량 제한을 만족하는 가장 높은 품질을 찾는다
        for quality in range(95, 9, -5):
            img.save(out, "JPEG", quality=quality, dpi=(dpi, dpi), optimize=True)
            size_kb = out.stat().st_size / 1024
            if size_kb <= max_kb:
                return PhotoResult(str(out), target_w, target_h, round(size_kb, 1), quality)

    out.unlink(missing_ok=True)
    raise ValueError(
        f"품질을 최저로 낮춰도 {max_kb}KB 이하로 줄일 수 없습니다. "
        "원본 사진이나 공고 조건을 확인해 주세요."
    )
