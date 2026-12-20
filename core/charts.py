"""Small server-side SVG charts (no JavaScript library): bars, lines, donuts, progress rings.

Every function returns safe HTML. Charts are drawn right-to-left (first category on the
right) to match the Arabic pages, scale with their container (viewBox) and print well.
"""
import math

from django.utils.html import escape
from django.utils.safestring import mark_safe

BLUE, BLUE_D, GOLD, RED, GREEN, MUTED, LINE = "#0b74b0", "#0a4f7a", "#f2b705", "#b8382f", "#1f8a5b", "#5d6b78", "#e2e8ee"
PALETTE = [BLUE, GOLD, "#6b3a1f", GREEN, RED, "#7c5cbf", "#2aa4c9", "#d9822b"]


def fmt(n):
    # narrow no-break space: a number separator for the bidi algorithm, so "1 000" never flips in Arabic text
    return f"{int(round(n or 0)):,}".replace(",", "\u202f")


def short(n):
    """Compact axis label: 1 250 000 -> 1.25M, 48 000 -> 48k."""
    n = int(n or 0)
    if abs(n) >= 1_000_000:
        s = f"{n / 1_000_000:.2f}".rstrip("0").rstrip(".")
        return f"{s}M"
    if abs(n) >= 10_000:
        return f"{round(n / 1000)}k"
    return fmt(n)


def _nice_max(v):
    if v <= 0:
        return 1
    exp = 10 ** math.floor(math.log10(v))
    for m in (1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        if m * exp >= v:
            return m * exp
    return 10 * exp


def _t(x, y, s, size=12, anchor="middle", fill=MUTED, weight=400, extra=""):
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" text-anchor="{anchor}" fill="{fill}" '
            f'font-weight="{weight}" {extra}>{escape(s)}</text>')


def _frame(w, h, body, label):
    return (f'<svg class="chart" viewBox="0 0 {w} {h}" role="img" aria-label="{escape(label)}" '
            f'xmlns="http://www.w3.org/2000/svg" font-family="IBM Plex Sans Arabic, Tahoma, sans-serif">{body}</svg>')


def _axes(w, h, left, right, top, bottom, vmax, ticks=4, signed_min=0):
    """Horizontal grid lines + value labels on the right side (RTL). Returns (svg, y_of)."""
    vmin = signed_min
    span = (vmax - vmin) or 1
    if span < 1000:  # small counts: pick a tick count that gives whole numbers (0, 5, 10... not 2.5)
        ticks = next((t for t in (4, 5, 3, 2, 6) if span % t == 0), ticks)
    if span <= 3:
        ticks = max(int(span), 1)

    def y_of(v):
        return top + (vmax - v) * (h - top - bottom) / span

    out = []
    for i in range(ticks + 1):
        v = vmin + span * i / ticks
        y = y_of(v)
        out.append(f'<line x1="{left}" x2="{w - right}" y1="{y:.1f}" y2="{y:.1f}" stroke="{LINE}" '
                   f'{"" if v else 'stroke-width="1.5"'}/>')
        out.append(_t(w - right + 6, y + 5, short(v), 13, "start", extra='direction="ltr" unicode-bidi="plaintext"'))
    if vmin < 0:
        y0 = y_of(0)
        out.append(f'<line x1="{left}" x2="{w - right}" y1="{y0:.1f}" y2="{y0:.1f}" stroke="{MUTED}" stroke-width="1"/>')
    return "".join(out), y_of


def legend(items):
    """items: [(label, color)] or [(label, color, dashed)] -> HTML legend row."""
    spans = []
    for it in items:
        lab, color, dashed = it[0], it[1], (it[2] if len(it) > 2 else False)
        bg = f"repeating-linear-gradient(90deg,{color} 0 4px,transparent 4px 7px)" if dashed else color
        spans.append(f'<span><i style="background:{bg}"></i>{escape(lab)}</span>')
    return mark_safe(f'<div class="legend">{"".join(spans)}</div>')


def bars(cats, series, height=240, label="", show_values=None, unit="أوقية", width=480, links=None):
    """Grouped vertical bars. series = [(name, [values], color)]; links = {category: url} makes a column clickable."""
    w, top, bottom, left, right = width, 24, 36, 6, 50
    n, k = len(cats), len(series)
    if not n:
        return mark_safe('<p class="muted">لا توجد بيانات بعد.</p>')
    vmax = _nice_max(max([max(v) for _, v, _ in series] + [0]))
    grid, y_of = _axes(w, height, left, right, top, bottom, vmax)
    plot_w = w - left - right
    step = plot_w / n
    gap = step * (0.28 if k == 1 else 0.22)
    bw = min((step - gap) / k, 64)
    gap = step - bw * k
    if show_values is None:
        show_values = n * k <= 10
    out = [grid]
    for i, c in enumerate(cats):
        x0 = w - right - (i + 1) * step + gap / 2  # RTL: first category on the right
        href = (links or {}).get(c)
        if href:
            out.append(f'<a href="{escape(href)}" class="bar-link" aria-label="{escape(str(c))}">'
                       f'<rect x="{x0 - gap / 4:.1f}" y="{top}" width="{step - gap / 2:.1f}" height="{height - top:.1f}" '
                       f'fill="transparent"/>')
        for j, (name, vals, color) in enumerate(series):
            v = vals[i] or 0
            x = x0 + (k - 1 - j) * bw
            y = y_of(v)
            hgt = max(y_of(0) - y, 0)
            out.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw - 2:.1f}" height="{hgt:.1f}" rx="3" fill="{color}">'
                       f'<title>{escape(name)} — {escape(c)}: {fmt(v)} {unit}</title></rect>')
            if show_values and v:
                out.append(_t(x + (bw - 2) / 2, y - 6, short(v), 13, fill="#1c2630", weight=700))
        out.append(_t(x0 + (step - gap) / 2, height - bottom + 21, str(c), 13.5, fill="#1c2630"))
        if href:
            out.append("</a>")
    return mark_safe(_frame(w, height, "".join(out), label))


def lines(cats, series, height=240, label="", unit="أوقية", area_first=True, width=480):
    """Line chart. series = [(name, [values], color, dashed)]; values may be negative."""
    w, top, bottom, left, right = width, 18, 36, 14, 50
    n = len(cats)
    if not n:
        return mark_safe('<p class="muted">لا توجد بيانات بعد.</p>')
    allv = [v for _, vals, *_ in series for v in vals]
    vmax = _nice_max(max(allv)) if max(allv + [0]) > 0 else (0 if min(allv + [0]) < 0 else 1)
    vmin = -_nice_max(-min(allv)) if min(allv + [0]) < 0 else 0
    grid, y_of = _axes(w, height, left, right, top, bottom, vmax, signed_min=vmin)
    plot_w = w - left - right
    step = plot_w / max(n - 1, 1)

    def x_of(i):
        return w - right - i * step if n > 1 else w - right - plot_w / 2

    out = [grid]
    every = max(1, math.ceil(n / (12 if w > 700 else 6)))
    for i, c in enumerate(cats):
        if i % every == 0 or i == n - 1:
            out.append(_t(x_of(i), height - bottom + 21, str(c), 13, fill="#1c2630"))
    for si, (name, vals, color, dashed) in enumerate(series):
        pts = [(x_of(i), y_of(v or 0)) for i, v in enumerate(vals)]
        path = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
        if si == 0 and area_first and n > 1:
            base = y_of(max(vmin, 0))
            out.append(f'<polygon points="{pts[0][0]:.1f},{base:.1f} {path} {pts[-1][0]:.1f},{base:.1f}" '
                       f'fill="{color}" opacity=".12"/>')
        dash = ' stroke-dasharray="6 5"' if dashed else ""
        out.append(f'<polyline points="{path}" fill="none" stroke="{color}" stroke-width="2.5" '
                   f'stroke-linejoin="round" stroke-linecap="round"{dash}/>')
        if not dashed:
            for (x, y), c, v in zip(pts, cats, vals):
                out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="#fff" stroke="{color}" stroke-width="2">'
                           f'<title>{escape(name)} — {escape(c)}: {fmt(v)} {unit}</title></circle>')
    return mark_safe(_frame(w, height, "".join(out), label))


def donut(segments, center="", sub="", label="", size=200, unit="", stack=False):
    """segments = [(label, value, color)] -> donut SVG + legend with values and percentages."""
    total = sum(v for _, v, _ in segments)
    r, sw = 70, 26
    cx = cy = size / 2
    circ = 2 * math.pi * r
    out = [f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{LINE}" stroke-width="{sw}"/>']
    off = 0
    for name, v, color in segments:
        if not v or not total:
            continue
        ln = circ * v / total
        out.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{color}" stroke-width="{sw}" '
                   f'stroke-dasharray="{ln:.2f} {circ - ln:.2f}" stroke-dashoffset="{-off:.2f}" '
                   f'transform="rotate(-90 {cx} {cy})"><title>{escape(name)}: {fmt(v)} {unit} '
                   f'({round(v * 100 / total)}%)</title></circle>')
        off += ln
    out.append(_t(cx, cy + 6, center, 24, fill="#1c2630", weight=800))
    if sub:
        out.append(_t(cx, cy + 26, sub, 12))
    svg = _frame(size, size, "".join(out), label)
    rows = "".join(
        f'<li><i style="background:{c}"></i><span>{escape(n)}</span><b>{fmt(v)}{" " + unit if unit else ""}</b>'
        f'<small>{round(v * 100 / total) if total else 0}%</small></li>' for n, v, c in segments)
    return mark_safe(f'<div class="donut{" stack" if stack else ""}">{svg}<ul class="donut-legend">{rows}</ul></div>')


def ring(pct, center="", sub="", color=BLUE, size=130):
    """Single progress ring (0–100)."""
    pct = max(0, min(100, pct))
    r, sw = 50, 13
    c = size / 2
    circ = 2 * math.pi * r
    ln = circ * pct / 100
    body = (f'<circle cx="{c}" cy="{c}" r="{r}" fill="none" stroke="{LINE}" stroke-width="{sw}"/>'
            f'<circle cx="{c}" cy="{c}" r="{r}" fill="none" stroke="{color}" stroke-width="{sw}" stroke-linecap="round" '
            f'stroke-dasharray="{ln:.2f} {circ:.2f}" transform="rotate(-90 {c} {c})"/>'
            + _t(c, c + 7, center, 22, fill="#1c2630", weight=800)
            + (_t(c, c + 25, sub, 11) if sub else ""))
    return mark_safe(_frame(size, size, body, f"{pct}%"))
