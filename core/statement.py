"""Yearly account statement of one member (Arabic PDF, A4): installments, payments and totals."""
from io import BytesIO

from django.conf import settings
from django.db.models import F
from django.utils import timezone

from .receipts import (BLUE, BLUE_D, BLUE_L, GOLD, GREEN, INK, LINE, MUTED, ORG, ORG2, RED,
                       _logo_jpeg, _money, _register_fonts)


def statement_pdf(member, year):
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
        c.drawCentredString(W / 2, 6.5 * mm, f"zeinebi.pythonanywhere.com   ·   {timezone.localtime():%d/%m/%Y %H:%M}   ·   {page}")

    page = 1
    y = header() - 14 * mm
    c.setFillColor(C(INK))
    c.setFont("Taj-X", 19)
    c.drawRightString(W - M, y, ar(f"كشف حساب الاشتراكات — سنة {year}"))
    y -= 9 * mm
    c.setFont("Taj", 10.5)
    c.setFillColor(C(MUTED))
    info = f"العضو: {member.name}   ·   الفئة: {_money(member.category)} أوقية / شهر   ·   تاريخ الإصدار: {today:%d/%m/%Y}"
    c.drawRightString(W - M, y, ar(info))

    # ---------- three totals ----------
    due, paid, arrears = member.year_due(year), member.year_paid(year), member.year_arrears(year)
    boxes = [("المستحق حتى اليوم", due, BLUE, BLUE_L), ("المسدد", paid, GREEN, "#e4f4ec"),
             ("المتأخرات", arrears, RED if arrears else GREEN, "#fbe9e7" if arrears else "#e4f4ec")]
    y -= 9 * mm
    bw, gap, bh = (W - 2 * M - 2 * 6 * mm) / 3, 6 * mm, 22 * mm
    for i, (lab, val, col, bg) in enumerate(boxes):
        x = W - M - (i + 1) * bw - i * gap
        c.setFillColor(C(bg))
        c.setStrokeColor(C(col))
        c.setLineWidth(0.8)
        c.roundRect(x, y - bh, bw, bh, 3.5 * mm, stroke=1, fill=1)
        c.setFillColor(C(MUTED))
        c.setFont("Taj-B", 9.5)
        c.drawRightString(x + bw - 5 * mm, y - 7 * mm, ar(lab))
        c.setFillColor(C(col))
        c.setFont("Taj-X", 17)
        c.drawRightString(x + bw - 5 * mm, y - 16.5 * mm, _money(val))
        c.setFont("Taj", 8.5)
        c.setFillColor(C(MUTED))
        c.drawString(x + 5 * mm, y - 16 * mm, ar("أوقية"))
    y -= bh + 12 * mm

    def table(title, heads, widths, rows, y):
        """Right-to-left table; returns the new y. Starts a new page when needed."""
        nonlocal page
        c.setFillColor(C(INK))
        c.setFont("Taj-X", 13)
        c.drawRightString(W - M, y, ar(title))
        y -= 5 * mm
        total_w = W - 2 * M
        xs, x = [], W - M
        for w in widths:
            xs.append(x)
            x -= w * total_w
        rh = 8.5 * mm

        def head_row(y):
            c.setFillColor(C(BLUE_L))
            c.roundRect(M, y - rh, total_w, rh, 2 * mm, stroke=0, fill=1)
            c.setFillColor(C(BLUE_D))
            c.setFont("Taj-B", 9.5)
            for h, xr in zip(heads, xs):
                c.drawRightString(xr - 3 * mm, y - 5.6 * mm, ar(h))
            return y - rh

        y = head_row(y)
        if not rows:
            c.setFillColor(C(MUTED))
            c.setFont("Taj", 10)
            c.drawRightString(W - M - 3 * mm, y - 6 * mm, ar("لا توجد بيانات."))
            return y - 10 * mm
        for row in rows:
            if y - rh < 26 * mm:
                footer(page)
                c.showPage()
                page += 1
                y = header() - 12 * mm
                y = head_row(y)
            for i, (val, xr) in enumerate(zip(row, xs)):
                color = INK
                if isinstance(val, tuple):
                    val, color = val
                font = "Taj-B" if i == 0 else "Taj"
                room = widths[i] * total_w - 5 * mm
                val = str(val)
                while len(val) > 1 and c.stringWidth(ar(val), font, 10) > room:  # trim to fit its column
                    val = val[:-2].rstrip() + "…"
                c.setFillColor(C(color))
                c.setFont(font, 10)
                c.drawRightString(xr - 3 * mm, y - 5.8 * mm, ar(val))
            c.setStrokeColor(C(LINE))
            c.setLineWidth(0.5)
            c.line(M, y - rh, W - M, y - rh)
            y -= rh
        return y - 9 * mm

    plan = SubscriptionYear.objects.filter(year=year).first()
    colors = {"paid": GREEN, "open": GOLD, "late": RED, "upcoming": MUTED}
    if plan is not None:
        rows = []
        for r in subs.member_installments(member, plan, today):
            label = subs.STATE_LABELS[r["state"]][0]
            if r["partial"] and r["state"] != "paid":
                label += " (جزئياً)"
            rows.append([f"الدفعة {r['inst'].ordinal}",
                         f"{r['inst'].start_date:%d/%m} — {r['inst'].end_date:%d/%m/%Y}",
                         _money(r["amount"]), _money(r["remaining"]), (label, colors[r["state"]])])
        y = table("الدفعات المقررة", ["الدفعة", "فترة السداد", "القيمة", "المتبقي", "الحالة"],
                  [0.17, 0.3, 0.16, 0.16, 0.21], rows, y)

    pays = member.payments.filter(year=year).order_by(F("date").asc(nulls_first=True), "id")
    rows = [[p.date_label, p.receipt_no, str(p.installments.normalize()).replace(".", ","),
             _money(p.amount), p.note[:40] or "—"] for p in pays]
    y = table("الدفعات المسددة", ["التاريخ", "رقم الإيصال", "عدد الدفعات", "المبلغ", "ملاحظة"],
              [0.27, 0.2, 0.13, 0.14, 0.26], rows, y)

    footer(page)
    c.showPage()
    c.save()
    return buf.getvalue()
