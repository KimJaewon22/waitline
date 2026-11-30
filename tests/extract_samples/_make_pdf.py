import sys
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import Table, TableStyle
pdfmetrics.registerFont(TTFont("KR", "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", subfontIndex=0))
c = canvas.Canvas(sys.argv[1], pagesize=A4)
y = 800
for line in ["[체험 예약 확인서]", "예약번호: EXP-2026-0002", "상품명: 제주 체험", "이용 일시: 2026-12-21 10:00",
             "예약 인원: 3명", "결제 금액: 90,000원", "최소 참여 인원: 3명", "", "취소 규정"]:
    c.setFont("KR", 12); c.drawString(60, y, line); y -= 22
t = Table([["취소 시점", "수수료"], ["2026-12-10 18:00 전까지 취소", "무료"], ["2026-12-11 18:00 전까지 취소", "수수료 20,000원"]], colWidths=[260, 150])
t.setStyle(TableStyle([("FONTNAME", (0,0), (-1,-1), "KR"), ("GRID", (0,0), (-1,-1), 0.8, colors.black)]))
w, h = t.wrapOn(c, 0, 0); t.drawOn(c, 60, y - h); c.showPage(); c.save()
