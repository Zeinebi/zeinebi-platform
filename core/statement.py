"""Yearly account statement of one member (Arabic PDF, A4): installments, payments and totals."""
from io import BytesIO

from django.conf import settings
from django.db.models import F
from django.utils import timezone

from .receipts import (BLUE, BLUE_D, BLUE_L, GOLD, GREEN, INK, LINE, MUTED, ORG, ORG2, RED,
                       _logo_jpeg, _money, _register_fonts)


AMBER, AMBER_L = "#8a5a00", "#fdf1cf"
GREEN_L, RED_L, GREY_L = "#e4f4ec", "#fbe9e7", "#eef2f5"


def statement_pdf(member, year):
    """The PDF is drawn twice: the first pass only counts the pages ("page 1 of N")."""
    return _draw(member, year, _draw(member, year, 0)[1])[0]


def _draw(member, year, n_pages):
    import arabic_reshaper
    from bidi.algorithm import get_display
    from reportlab.lib.colors import HexColor, white
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    from . import subscriptions as subs
    from .models import SubscriptionYear

    _register_fonts()
    C = HexColor

    def ar(t):
        t = str(t)
        return get_display(arabic_reshaper.reshape(t)) if any("؀" <= ch <= "ۿ" for ch in t) else t

    W, H = A4
    M = 16 * mm
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f"كشف حساب {member.name} {year}")
    c.setAuthor(ORG)
    today = timezone.localdate()

    def header():
        hh = 34 * mm
        c.setFillColor(C(BLUE))
        c.rect(0, H - hh, W, hh, stroke=0, fill=1)
        c.setFillColor(C(BLUE_D))
        c.circle(22 * mm, H - 4 * mm, 24 * mm, stroke=0, fill=1)
        c.setFillColor(C(BLUE))
        c.circle(22 * mm, H - 4 * mm, 16 * mm, stroke=0, fill=1)
        c.setFillColor(C(GOLD))
        c.rect(0, H - hh - 1.6 * mm, W, 1.6 * mm, stroke=0, fill=1)
        r = 12 * mm
        cx, cy = W - M - r, H - hh / 2
        c.setFillColor(white)
        c.circle(cx, cy, r, stroke=0, fill=1)
        try:
            c.saveState()
            p = c.beginPath()
            p.circle(cx, cy, r - 1.2 * mm)
            c.clipPath(p, stroke=0, fill=0)
            s = 2 * (r - 1.2 * mm)
            c.drawImage(ImageReader(_logo_jpeg(settings.BASE_DIR / "core" / "static" / "core" / "logo.webp")),
                        cx - s / 2, cy - s / 2, s, s)
            c.restoreState()
        except Exception:
            c.restoreState()
        tx = cx - r - 5 * mm
        c.setFillColor(white)
        c.setFont("Taj-X", 17)
        c.drawRightString(tx, cy + 2.5 * mm, ar(ORG))
        c.setFont("Taj", 10.5)
        c.setFillColor(C("#d6ebf7"))
        c.drawRightString(tx, cy - 5 * mm, ar(ORG2))
        return H - hh - 1.6 * mm

    def footer(page):
        c.setStrokeColor(C(GOLD))
        c.setLineWidth(1)
        c.line(M, 17 * mm, W - M, 17 * mm)
        c.setFillColor(C(MUTED))
        c.setFont("Taj", 8.5)
        c.drawCentredString(W / 2, 11.5 * mm, ar("كشف صادر عن منصة المكتب. للاستفسار، يرجى التواصل مع المسؤول المالي."))
        c.setFont("Taj", 8)
        c.drawString(M, 6.5 * mm, "zeinebi.pythonanywhere.com")
        c.drawCentredString(W / 2, 6.5 * mm, f"{timezone.localtime():%d/%m/%Y %H:%M}")
        c.drawRightString(W - M, 6.5 * mm, ar(f"الصفحة {page} من {n_pages}"))

    def fit(text, font, size, room):
        """Shaped text and the size that fits `room` (smaller first, then cut)."""
        text = str(text)
        while size > 8 and c.stringWidth(ar(text), font, size) > room:
            size -= 0.5
        while len(text) > 1 and c.stringWidth(ar(text), font, size) > room:
            text = text[:-2].rstrip() + "…"
        return ar(text), size

    def pill(xr, y, label, fg, bg, room):
        """Rounded label whose right edge is at `xr`, on the text line `y`."""
        txt, size = fit(label, "Taj-B", 10, room - 6 * mm)
        w = c.stringWidth(txt, "Taj-B", size) + 6 * mm
        c.setFillColor(C(bg))
        c.roundRect(xr - w, y - 2.1 * mm, w, 6.4 * mm, 3.2 * mm, stroke=0, fill=1)
        c.setFillColor(C(fg))
        c.setFont("Taj-B", size)
        c.drawRightString(xr - 3 * mm, y, txt)

    page = 1
    y = header() - 14 * mm
    c.setFillColor(C(INK))
    c.setFont("Taj-X", 20)
    c.drawRightString(W - M, y, ar(f"كشف حساب الاشتراكات لسنة {year}"))

    # ---------- member ----------
    y -= 7 * mm
    ih = 17 * mm
    c.setFillColor(C("#f6f9fb"))
    c.setStrokeColor(C(LINE))
    c.setLineWidth(0.8)
    c.roundRect(M, y - ih, W - 2 * M, ih, 3 * mm, stroke=1, fill=1)
    xr = W - M - 5 * mm
    for lab, val, w in (("العضو", member.name, 0.46), ("الفئة", f"{_money(member.category)} أوقية / شهر", 0.3),
                        ("تاريخ الإصدار", f"{today:%d/%m/%Y}", 0.24)):
        cw = w * (W - 2 * M - 10 * mm)
        c.setFillColor(C(MUTED))
        c.setFont("Taj", 9.5)
        c.drawRightString(xr, y - 6.2 * mm, ar(lab))
        txt, size = fit(val, "Taj-B", 12.5, cw - 4 * mm)
        c.setFillColor(C(INK))
        c.setFont("Taj-B", size)
        c.drawRightString(xr, y - 12.8 * mm, txt)
        xr -= cw
    y -= ih

    # ---------- three totals ----------
    due, paid, arrears = member.year_due(year), member.year_paid(year), member.year_arrears(year)
    boxes = [("المستحق حتى اليوم", due, BLUE, BLUE_L), ("المسدد", paid, GREEN, GREEN_L),
             ("المتأخرات", arrears, RED if arrears else GREEN, RED_L if arrears else GREEN_L)]
    y -= 6 * mm
    bw, gap, bh = (W - 2 * M - 2 * 6 * mm) / 3, 6 * mm, 22 * mm
    for i, (lab, val, col, bg) in enumerate(boxes):
        x = W - M - (i + 1) * bw - i * gap
        c.setFillColor(C(bg))
        c.setStrokeColor(C(col))
        c.setLineWidth(0.8)
        c.roundRect(x, y - bh, bw, bh, 3.5 * mm, stroke=1, fill=1)
        c.setFillColor(C(MUTED))
        c.setFont("Taj-B", 10.5)
        c.drawRightString(x + bw - 5 * mm, y - 7 * mm, ar(lab))
        c.setFillColor(C(col))
        c.setFont("Taj-X", 19)
        c.drawRightString(x + bw - 5 * mm, y - 16.5 * mm, _money(val))
        c.setFont("Taj", 9.5)
        c.setFillColor(C(MUTED))
        c.drawString(x + 5 * mm, y - 16 * mm, ar("أوقية"))
    y -= bh + 6 * mm

    # ---------- situation in one sentence ----------
    plan = SubscriptionYear.objects.filter(year=year).first()
    insts = subs.member_installments(member, plan, today) if plan is not None else []
    late = [r for r in insts if r["state"] == "late"]
    now = [r for r in insts if r["state"] == "open"]
    if arrears:
        msg = f"المبلغ المتبقي عليك حتى اليوم: {_money(arrears)} أوقية."
        if now and not late:
            msg += f" آخر أجل للسداد: {now[-1]['inst'].end_date:%d/%m/%Y}."
        fg, bg = (AMBER, AMBER_L) if now and not late else (RED, RED_L)
    elif insts and all(r["state"] == "paid" for r in insts):
        msg, fg, bg = f"سددت جميع دفعات سنة {year}. شكراً لك.", GREEN, GREEN_L
    else:
        msg, fg, bg = "سددت كل المستحق عليك حتى اليوم. شكراً لك.", GREEN, GREEN_L
    c.setFillColor(C(bg))
    c.roundRect(M, y - 11 * mm, W - 2 * M, 11 * mm, 3 * mm, stroke=0, fill=1)
    txt, size = fit(msg, "Taj-B", 11.5, W - 2 * M - 10 * mm)
    c.setFillColor(C(fg))
    c.setFont("Taj-B", size)
    c.drawRightString(W - M - 5 * mm, y - 7 * mm, txt)
    y -= 23 * mm

    def new_page():
        nonlocal page
        footer(page)
        c.showPage()
        page += 1
        return header() - 12 * mm

    def table(title, heads, widths, rows, y, total=None):
        """Right-to-left table with an optional total row; returns the new y."""
        total_w, rh = W - 2 * M, 10 * mm
        if y - 3 * rh < 26 * mm:  # never leave a title alone at the bottom
            y = new_page()
        c.setFillColor(C(INK))
        c.setFont("Taj-X", 14)
        c.drawRightString(W - M, y, ar(title))
        y -= 5 * mm
        xs, x = [], W - M
        for w in widths:
            xs.append(x)
            x -= w * total_w

        def head_row(y):
            c.setFillColor(C(BLUE_D))
            c.roundRect(M, y - rh, total_w, rh, 2 * mm, stroke=0, fill=1)
            c.setFillColor(white)
            c.setFont("Taj-B", 10.5)
            for h, xr in zip(heads, xs):
                c.drawRightString(xr - 4 * mm, y - 6.5 * mm, ar(h))
            return y - rh

        def cells(row, y, bold=False):
            for i, (val, xr) in enumerate(zip(row, xs)):
                room = widths[i] * total_w - 6 * mm
                if isinstance(val, tuple):
                    pill(xr - 4 * mm, y - 6.5 * mm, *val, room)
                    continue
                font = "Taj-B" if bold or i == 0 else "Taj"
                txt, size = fit(val, font, 11, room)
                c.setFillColor(C(INK))
                c.setFont(font, size)
                c.drawRightString(xr - 4 * mm, y - 6.5 * mm, txt)

        y = head_row(y)
        if not rows:
            c.setFillColor(C(MUTED))
            c.setFont("Taj", 11)
            c.drawRightString(W - M - 4 * mm, y - 7 * mm, ar("لا توجد دفعات مسجلة لهذه السنة."))
            return y - 21 * mm
        for n, row in enumerate(rows):
            if y - rh < 26 * mm:
                y = head_row(new_page())
            if n % 2:
                c.setFillColor(C("#f6f9fb"))
                c.rect(M, y - rh, total_w, rh, stroke=0, fill=1)
            cells(row, y)
            c.setStrokeColor(C(LINE))
            c.setLineWidth(0.5)
            c.line(M, y - rh, W - M, y - rh)
            y -= rh
        if total:
            if y - rh < 26 * mm:
                y = new_page()
            c.setFillColor(C(BLUE_L))
            c.roundRect(M, y - rh, total_w, rh, 2 * mm, stroke=0, fill=1)
            cells(total, y, bold=True)
            y -= rh
        return y - 12 * mm

    colors = {"paid": (GREEN, GREEN_L), "open": (AMBER, AMBER_L), "late": (RED, RED_L), "upcoming": (MUTED, GREY_L)}
    if insts:
        rows = []
        for r in insts:
            label = subs.STATE_LABELS[r["state"]][0]
            if r["partial"] and r["state"] != "paid":
                label += " (جزئياً)"
            rows.append([f"الدفعة {r['inst'].ordinal}",
                         f"من {r['inst'].start_date:%d/%m} إلى {r['inst'].end_date:%d/%m/%Y}",
                         _money(r["amount"]), _money(r["remaining"]), (label, *colors[r["state"]])])
        y = table("الدفعات المقررة", ["الدفعة", "فترة السداد", "القيمة", "المتبقي", "الحالة"],
                  [0.2, 0.31, 0.14, 0.14, 0.21], rows, y,
                  ["المجموع", "", _money(sum(r["amount"] for r in insts)), _money(sum(r["remaining"] for r in insts)), ""])

    pays = list(member.payments.filter(year=year).order_by(F("date").asc(nulls_first=True), "id"))
    units = lambda d: str(d.normalize().__format__("f")).replace(".", ",")
    rows = [[p.date_label, p.receipt_no, units(p.installments), _money(p.amount)] for p in pays]
    y = table("الدفعات المسددة", ["تاريخ الدفع", "رقم الإيصال", "عدد الدفعات", "المبلغ"], [0.32, 0.28, 0.2, 0.2], rows, y,
              ["المجموع", "", units(sum(p.installments for p in pays)), _money(sum(p.amount for p in pays))] if pays else None)

    c.setFillColor(C(MUTED))
    c.setFont("Taj", 9.5)
    c.drawRightString(W - M, y + 4 * mm, ar("جميع المبالغ بالأوقية القديمة."))

    footer(page)
    c.showPage()
    c.save()
    return buf.getvalue(), page
