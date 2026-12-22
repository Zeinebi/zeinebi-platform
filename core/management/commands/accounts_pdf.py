"""Turn MEMBER_ACCOUNTS.md (or BUREAU_ACCOUNTS.md) into a printable Arabic PDF.

The PDF has the full list, then one cut-out slip per member to hand over.
It is written next to the source file, readable by the owner only.
Delete both files once the passwords are handed out.

    python3.12 manage.py accounts_pdf               # MEMBER_ACCOUNTS.md
    python3.12 manage.py accounts_pdf --source BUREAU_ACCOUNTS.md
"""
import os
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

SITE = "zeinebi.pythonanywhere.com/login/"


def find_font():
    candidates = []
    try:
        import matplotlib
        d = Path(matplotlib.__file__).parent / "mpl-data" / "fonts" / "ttf"
        candidates.append((d / "DejaVuSans.ttf", d / "DejaVuSans-Bold.ttf"))
    except ImportError:
        pass
    candidates += [
        (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
         Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")),
        (Path("C:/Windows/Fonts/tahoma.ttf"), Path("C:/Windows/Fonts/tahomabd.ttf")),
    ]
    for reg, bold in candidates:
        if reg.exists():
            return reg, bold if bold.exists() else reg
    raise CommandError("No Arabic-capable font found (DejaVu Sans or Tahoma).")


def parse(text):
    """Return (headers, rows) from the first markdown table in text."""
    lines = [l.strip() for l in text.splitlines() if l.strip().startswith("|")]
    if len(lines) < 3:
        raise CommandError("No table found in the source file.")
    cells = lambda l: [c.strip().strip("`") for c in l.strip("|").split("|")]
    return cells(lines[0]), [cells(l) for l in lines[2:]]


class Command(BaseCommand):
    help = "Build a printable PDF of the temporary passwords (list + cut-out slips)."

    def add_arguments(self, parser):
        parser.add_argument("--source", default="MEMBER_ACCOUNTS.md")

    def handle(self, *args, source, **opts):
        import arabic_reshaper
        from bidi.algorithm import get_display
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.units import mm
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.pdfgen import canvas

        src = Path(settings.BASE_DIR) / source
        if not src.exists():
            raise CommandError(f"{source} not found: nothing to convert.")
        headers, rows = parse(src.read_text(encoding="utf-8"))
        idx = {h: i for i, h in enumerate(headers)}
        need = ["الاسم", "اسم المستخدم", "كلمة المرور المؤقتة"]
        if any(h not in idx for h in need):
            raise CommandError("Unexpected table columns.")
        cols = [h for h in headers if h in ("رقم", "الاسم", "الهاتف", "المنصب",
                                             "اسم المستخدم", "كلمة المرور المؤقتة")]

        reg, bold = find_font()
        pdfmetrics.registerFont(TTFont("Ar", str(reg)))
        pdfmetrics.registerFont(TTFont("ArB", str(bold)))
        ar = lambda s: get_display(arabic_reshaper.reshape(str(s)))

        out = src.with_suffix(".pdf")
        W, H = A4
        c = canvas.Canvas(str(out), pagesize=A4)
        c.setTitle("Temporary passwords")
        green = colors.HexColor("#0f5132")
        M = 15 * mm

        # ---------- list pages ----------
        widths = {"رقم": 12, "الاسم": 62, "الهاتف": 28, "المنصب": 40,
                  "اسم المستخدم": 30, "كلمة المرور المؤقتة": 36}
        total = sum(widths[h] for h in cols)
        scale = (W - 2 * M) / (total * mm)
        colw = [widths[h] * mm * scale for h in cols]
        row_h = 7.2 * mm

        def header(page):
            c.setFillColor(green)
            c.setFont("ArB", 15)
            c.drawRightString(W - M, H - M - 4 * mm, ar("حسابات الدخول — كلمات مرور مؤقتة"))
            c.setFont("Ar", 9)
            c.setFillColor(colors.HexColor("#842029"))
            c.drawRightString(W - M, H - M - 11 * mm, ar(
                "سري: سلّم كل عضو السطر الخاص به فقط، وعليه تغيير كلمة المرور عند تسجيل الدخول لأول مرة. أتلف هذه الورقة بعد التوزيع."))
            c.setFillColor(colors.grey)
            c.drawString(M, H - M - 4 * mm, f"{SITE}   —   {page}")
            y = H - M - 20 * mm
            x = W - M
            c.setFillColor(green)
            c.rect(M, y - 2 * mm, W - 2 * M, row_h, stroke=0, fill=1)
            c.setFillColor(colors.white)
            c.setFont("ArB", 9.5)
            for h, w in zip(cols, colw):
                c.drawCentredString(x - w / 2, y + 0.4 * mm, ar(h))
                x -= w
            return y - row_h

        page = 1
        y = header(page)
        for n, r in enumerate(rows):
            if y < M + row_h:
                c.showPage()
                page += 1
                y = header(page)
            if n % 2:
                c.setFillColor(colors.HexColor("#eef5f0"))
                c.rect(M, y - 2 * mm, W - 2 * M, row_h, stroke=0, fill=1)
            x = W - M
            for h, w in zip(cols, colw):
                v = r[idx[h]] if idx[h] < len(r) else ""
                latin = h in ("اسم المستخدم", "كلمة المرور المؤقتة", "الهاتف", "رقم")
                c.setFillColor(colors.black)
                c.setFont("ArB" if h == "كلمة المرور المؤقتة" else "Ar", 10.5 if latin else 9.5)
                c.drawCentredString(x - w / 2, y + 0.3 * mm, v if latin else ar(v))
                x -= w
            y -= row_h

        # ---------- cut-out slips: 2 columns x 6 rows ----------
        sw, sh = (W - 2 * M) / 2, (H - 2 * M) / 6
        for n, r in enumerate(rows):
            k = n % 12
            if k == 0:
                c.showPage()
            col, line = k % 2, k // 2
            x0 = W - M - (col + 1) * sw
            y0 = H - M - (line + 1) * sh
            c.setDash(3, 3)
            c.setStrokeColor(colors.grey)
            c.rect(x0, y0, sw, sh, stroke=1, fill=0)
            c.setDash()
            right = x0 + sw - 6 * mm
            c.setFillColor(green)
            c.setFont("ArB", 11)
            c.drawRightString(right, y0 + sh - 9 * mm, ar(r[idx["الاسم"]]))
            c.setFillColor(colors.black)
            c.setFont("Ar", 9.5)
            c.drawRightString(right, y0 + sh - 17 * mm, ar("اسم المستخدم:"))
            c.drawRightString(right, y0 + sh - 25 * mm, ar("كلمة المرور المؤقتة:"))
            c.setFont("ArB", 12)
            c.drawString(x0 + 8 * mm, y0 + sh - 17 * mm, r[idx["اسم المستخدم"]])
            c.drawString(x0 + 8 * mm, y0 + sh - 25 * mm, r[idx["كلمة المرور المؤقتة"]])
            c.setFont("Ar", 8)
            c.setFillColor(colors.grey)
            c.drawRightString(right, y0 + 11 * mm, ar("غيّر كلمة المرور بعد أول تسجيل دخول (لوحة التحكم ← تغيير كلمة المرور)"))
            c.drawRightString(right, y0 + 5 * mm, SITE)
        c.save()
        try:
            os.chmod(out, 0o600)
        except OSError:
            pass
        self.stdout.write(self.style.SUCCESS(f"{len(rows)} rows written to {out.name}"))
