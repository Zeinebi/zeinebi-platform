"""Arabic PDF receipt of one subscription payment (reportlab, A5)."""
from io import BytesIO

from django.conf import settings
from django.utils import timezone

ORG = "مكتب شباب أهل بلات الزينبيون"
ORG2 = "منظمة بلات للتكافل الاجتماعي والتنمية"


def _money(n):
    return f"{int(n):,}".replace(",", " ")


def receipt_pdf(p):
    import arabic_reshaper
    from bidi.algorithm import get_display
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A5
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas

    from .management.commands.accounts_pdf import find_font

    reg, bold = find_font()
    if "AR" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("AR", str(reg)))
        pdfmetrics.registerFont(TTFont("AR-B", str(bold)))
    ar = lambda t: get_display(arabic_reshaper.reshape(str(t)))

    blue, gold, ink, muted = colors.HexColor("#0b74b0"), colors.HexColor("#d99a00"), colors.HexColor("#1d2a33"), colors.HexColor("#6b7a86")
    buf = BytesIO()
    W, H = A5
    c = canvas.Canvas(buf, pagesize=A5)
    c.setTitle(f"إيصال {p.receipt_no}")

    # header band
    c.setFillColor(blue)
    c.rect(0, H - 34 * mm, W, 34 * mm, stroke=0, fill=1)
    logo = settings.BASE_DIR / "core" / "static" / "core" / "logo.webp"
    try:
        c.drawImage(ImageReader(str(logo)), 10 * mm, H - 29 * mm, 24 * mm, 24 * mm, mask="auto")
    except Exception:
        pass
    c.setFillColor(colors.white)
    c.setFont("AR-B", 15)
    c.drawRightString(W - 10 * mm, H - 15 * mm, ar(ORG))
    c.setFont("AR", 10)
    c.drawRightString(W - 10 * mm, H - 23 * mm, ar(ORG2))

    # title
    c.setFillColor(ink)
    c.setFont("AR-B", 17)
    c.drawCentredString(W / 2, H - 50 * mm, ar("إيصال تسديد اشتراك"))
    c.setFont("AR", 11)
    c.setFillColor(muted)
    c.drawCentredString(W / 2, H - 58 * mm, p.receipt_no)

    rows = [
        ("العضو", p.member.name),
        ("الفئة", f"{_money(p.member.category)} أوقية / شهر"),
        ("سنة الاشتراك", str(p.year)),
        ("عدد الدفعات", str(p.installments.normalize()).replace(".", ",")),
        ("المبلغ المدفوع", f"{_money(p.amount)} أوقية قديمة"),
        ("تاريخ التسديد", p.date.strftime("%d/%m/%Y")),
        ("سجّلها", (p.recorded_by.get_full_name() or p.recorded_by.username) if p.recorded_by else "مسؤول المالية"),
    ]
    if p.note:
        rows.append(("ملاحظة", p.note))
    y = H - 72 * mm
    x_label, x_value = W - 12 * mm, W - 52 * mm
    for i, (label, value) in enumerate(rows):
        if i % 2 == 0:
            c.setFillColor(colors.HexColor("#f2f7fb"))
            c.rect(10 * mm, y - 3 * mm, W - 20 * mm, 9 * mm, stroke=0, fill=1)
        c.setFillColor(muted)
        c.setFont("AR", 10.5)
        c.drawRightString(x_label, y, ar(label))
        c.setFillColor(ink)
        c.setFont("AR-B" if label == "المبلغ المدفوع" else "AR", 11.5)
        c.drawRightString(x_value, y, ar(value) if any("؀" <= ch <= "ۿ" for ch in value) else value)
        y -= 10 * mm

    if p.cancelled:
        c.saveState()
        c.setFillColor(colors.HexColor("#c0392b"))
        c.setFont("AR-B", 46)
        c.translate(W / 2, H / 2 - 10 * mm)
        c.rotate(30)
        c.setFillAlpha(0.18)
        c.drawCentredString(0, 0, ar("ملغاة"))
        c.restoreState()
        c.setFillColor(colors.HexColor("#c0392b"))
        c.setFont("AR", 10)
        c.drawRightString(W - 12 * mm, y - 2 * mm, ar(f"أُلغيت هذه الدفعة: {p.cancel_reason}"))

    # footer
    c.setStrokeColor(gold)
    c.setLineWidth(1.2)
    c.line(10 * mm, 22 * mm, W - 10 * mm, 22 * mm)
    c.setFillColor(muted)
    c.setFont("AR", 8.5)
    c.drawCentredString(W / 2, 15 * mm, ar("إيصال صادر من منصة المكتب — يمكن التحقق منه لدى مسؤول المالية."))
    c.drawCentredString(W / 2, 10 * mm, f"zeinebi.pythonanywhere.com  —  {timezone.localtime():%d/%m/%Y %H:%M}")
    c.showPage()
    c.save()
    return buf.getvalue()
