"""Arabic PDF receipt of one subscription payment (reportlab, A5, IBM Plex Sans Arabic font)."""
from io import BytesIO

from django.conf import settings
from django.utils import timezone

ORG = "مكتب شباب منظمة بلات"
ORG2 = "للتكافل الاجتماعي والتنمية"
FONTS = settings.BASE_DIR / "core" / "static" / "core" / "fonts"

BLUE = "#0b74b0"
BLUE_D = "#085a89"
BLUE_L = "#e8f3fa"
GOLD = "#d99a00"
GOLD_L = "#fff6dc"
INK = "#1d2a33"
MUTED = "#6b7a86"
LINE = "#dfe7ee"
GREEN = "#17794f"
RED = "#c0392b"


def _money(n):
    # no-break space: inside an Arabic sentence a plain space would show "2 000" as "000 2"
    return f"{int(n):,}".replace(",", "\u00a0")


_LOGO = {}


def _logo_jpeg(path, side=280):
    """Small JPEG copy of the logo (the 640 px original made every receipt ~800 KB)."""
    if "img" not in _LOGO:
        from PIL import Image
        im = Image.open(path).convert("RGB")
        im.thumbnail((side, side))
        out = BytesIO()
        im.save(out, "JPEG", quality=88)
        _LOGO["img"] = out.getvalue()
    return BytesIO(_LOGO["img"])


def _register_fonts():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    if "Taj" in pdfmetrics.getRegisteredFontNames():
        return
    pdfmetrics.registerFont(TTFont("Taj", str(FONTS / "IBMPlexSansArabic-Regular.ttf")))
    pdfmetrics.registerFont(TTFont("Taj-B", str(FONTS / "IBMPlexSansArabic-SemiBold.ttf")))
    pdfmetrics.registerFont(TTFont("Taj-X", str(FONTS / "IBMPlexSansArabic-Bold.ttf")))


def receipt_pdf(p):
    import arabic_reshaper
    from bidi.algorithm import get_display
    from reportlab.lib.colors import HexColor, white
    from reportlab.lib.pagesizes import A5
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    _register_fonts()
    C = HexColor

    def ar(t):
        return get_display(arabic_reshaper.reshape(str(t)))

    W, H = A5
    M = 11 * mm  # side margin
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=A5)
    c.setTitle(f"إيصال {p.receipt_no}")
    c.setAuthor(ORG)

    # ---------- header ----------
    hh = 38 * mm
    c.setFillColor(C(BLUE))
    c.rect(0, H - hh, W, hh, stroke=0, fill=1)
    c.setFillColor(C(BLUE_D))  # soft decorative circles
    c.circle(18 * mm, H - 6 * mm, 22 * mm, stroke=0, fill=1)
    c.setFillColor(C(BLUE))
    c.circle(18 * mm, H - 6 * mm, 15 * mm, stroke=0, fill=1)
    c.setFillColor(C(GOLD))
    c.rect(0, H - hh - 1.6 * mm, W, 1.6 * mm, stroke=0, fill=1)

    # logo in a white circle (right side, RTL)
    r = 13 * mm
    cx, cy = W - M - r, H - hh / 2
    c.setFillColor(white)
    c.circle(cx, cy, r, stroke=0, fill=1)
    logo = settings.BASE_DIR / "core" / "static" / "core" / "logo.webp"
    try:
        c.saveState()
        path = c.beginPath()
        path.circle(cx, cy, r - 1.2 * mm)
        c.clipPath(path, stroke=0, fill=0)
        s = 2 * (r - 1.2 * mm)
        c.drawImage(ImageReader(_logo_jpeg(logo)), cx - s / 2, cy - s / 2, s, s)
        c.restoreState()
    except Exception:
        c.restoreState()

    tx = cx - r - 5 * mm
    c.setFillColor(white)
    c.setFont("Taj-X", 16)
    c.drawRightString(tx, cy + 2.5 * mm, ar(ORG))
    c.setFont("Taj", 10)
    c.setFillColor(C("#d6ebf7"))
    c.drawRightString(tx, cy - 5 * mm, ar(ORG2))

    # ---------- title ----------
    y = H - hh - 15 * mm
    c.setFillColor(C(INK))
    c.setFont("Taj-X", 19)
    c.drawCentredString(W / 2, y, ar("إيصال سداد اشتراك"))
    # receipt number pill
    y -= 9 * mm
    label = p.receipt_no
    c.setFont("Taj-B", 10)
    tw = c.stringWidth(label, "Taj-B", 10) + 10 * mm
    c.setFillColor(C(BLUE_L))
    c.roundRect(W / 2 - tw / 2, y - 2.3 * mm, tw, 7 * mm, 3.5 * mm, stroke=0, fill=1)
    c.setFillColor(C(BLUE))
    c.drawCentredString(W / 2, y, label)

    # ---------- amount box ----------
    bh = 27 * mm
    by = y - 8 * mm - bh
    c.setFillColor(C(GOLD_L))
    c.setStrokeColor(C(GOLD))
    c.setLineWidth(0.8)
    c.roundRect(M, by, W - 2 * M, bh, 4 * mm, stroke=1, fill=1)
    c.setFillColor(C(MUTED))
    c.setFont("Taj-B", 10.5)
    c.drawRightString(W - M - 7 * mm, by + bh - 8 * mm, ar("المبلغ المسدد"))
    amount = _money(p.amount)
    c.setFillColor(C(INK))
    c.setFont("Taj-X", 26)
    unit = ar("أوقية قديمة")
    c.setFont("Taj-B", 11)
    uw = c.stringWidth(unit, "Taj-B", 11)
    c.setFont("Taj-X", 26)
    aw = c.stringWidth(amount, "Taj-X", 26)
    ax = W - M - 7 * mm
    c.drawRightString(ax, by + 7 * mm, amount)
    c.setFont("Taj-B", 11)
    c.setFillColor(C(MUTED))
    c.drawRightString(ax - aw - 3 * mm, by + 7.5 * mm, unit)

    # stamp (left of the amount box)
    paid = not p.cancelled
    col = C(GREEN) if paid else C(RED)
    sx, sy, sr = M + 20 * mm, by + bh / 2, 11.5 * mm
    c.saveState()
    c.translate(sx, sy)
    c.rotate(14)
    c.setStrokeColor(col)
    c.setLineWidth(1.6)
    c.circle(0, 0, sr, stroke=1, fill=0)
    c.setLineWidth(0.6)
    c.circle(0, 0, sr - 1.6 * mm, stroke=1, fill=0)
    c.setFillColor(col)
    c.setFont("Taj-X", 15)
    c.drawCentredString(0, -1 * mm, ar("مسددة" if paid else "ملغاة"))
    c.setFont("Taj", 6.5)
    c.drawCentredString(0, -6 * mm, p.date.strftime("%d/%m/%Y") if p.date else str(p.year))
    c.restoreState()

    # ---------- details: 2 columns ----------
    recorder = (p.recorded_by.get_full_name() or p.recorded_by.username) if p.recorded_by else "المسؤول المالي"
    fields = [
        ("العضو", p.member.name),
        ("الفئة", f"{_money(p.member.category)} أوقية / شهر"),
        ("سنة الاشتراك", str(p.year)),
        ("عدد الدفعات", str(p.installments.normalize()).replace(".", ",")),
        ("تاريخ الدفع", p.date.strftime("%d/%m/%Y") if p.date else
         (f"غير محدد — تقديري: {p.estimated_label}" if p.estimated_label else "غير محدد (من التقرير السنوي)")),
        ("المسجل", recorder),
    ]
    colw = (W - 2 * M - 6 * mm) / 2
    rowh = 12.5 * mm
    top = by - 6 * mm
    if p.cancelled:
        c.setFillColor(C(RED))
        c.setFont("Taj-B", 10)
        c.drawRightString(W - M, by - 6 * mm, ar(f"أُلغيت هذه الدفعة ولا تُحتسب. السبب: {p.cancel_reason[:60]}"))
        top -= 7 * mm
    for i, (lab, val) in enumerate(fields):
        col_i, row_i = i % 2, i // 2
        xr = W - M - col_i * (colw + 6 * mm)  # right edge of the cell (RTL: first column on the right)
        yt = top - row_i * rowh
        c.setFillColor(C(MUTED))
        c.setFont("Taj", 9)
        c.drawRightString(xr, yt - 4.5 * mm, ar(lab))
        c.setFillColor(C(INK))
        c.setFont("Taj-B", 12.5)
        txt = ar(val) if any("؀" <= ch <= "ۿ" for ch in val) else val
        c.drawRightString(xr, yt - 10 * mm, txt)
        c.setStrokeColor(C(LINE))
        c.setLineWidth(0.6)
        c.line(xr - colw, yt - rowh + 0.5 * mm, xr, yt - rowh + 0.5 * mm)
    y = top - 3 * rowh - 2 * mm

    if p.note:
        c.setFillColor(C(MUTED))
        c.setFont("Taj", 9)
        c.drawRightString(W - M, y - 4.5 * mm, ar("ملاحظة"))
        c.setFillColor(C(INK))
        c.setFont("Taj", 11)
        c.drawRightString(W - M, y - 10.5 * mm, ar(p.note[:70]))
        y -= 14 * mm

    # ---------- signature ----------
    sy0 = max(27 * mm, min(34 * mm, y - 15 * mm))
    c.setFillColor(C(MUTED))
    c.setFont("Taj", 9)
    c.drawRightString(W - M, sy0 + 9 * mm, ar("توقيع المسؤول المالي"))
    c.setStrokeColor(C(LINE))
    c.setLineWidth(0.8)
    c.line(W - M - 48 * mm, sy0, W - M, sy0)
    c.drawRightString(M + 40 * mm, sy0 + 9 * mm, ar("ختم المكتب"))
    c.setDash(2, 2)
    c.roundRect(M, sy0 - 8 * mm, 40 * mm, 15 * mm, 3 * mm, stroke=1, fill=0)
    c.setDash()

    # ---------- footer ----------
    c.setStrokeColor(C(GOLD))
    c.setLineWidth(1)
    c.line(M, 17 * mm, W - M, 17 * mm)
    c.setFillColor(C(MUTED))
    c.setFont("Taj", 8.5)
    c.drawCentredString(W / 2, 11.5 * mm, ar("إيصال صادر عن منصة المكتب، ويمكن التحقق منه لدى المسؤول المالي."))
    c.setFont("Taj", 8)
    c.drawCentredString(W / 2, 6.5 * mm, f"zeinebi.pythonanywhere.com   ·   {timezone.localtime():%d/%m/%Y %H:%M}")

    c.showPage()
    c.save()
    return buf.getvalue()
