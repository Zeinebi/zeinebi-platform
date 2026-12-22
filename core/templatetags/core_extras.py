from django import template
from django.utils.html import format_html

register = template.Library()


@register.filter
def role_label(role):
    """Title shown for a role (the stored group name stays unchanged)."""
    from core.roles import label
    return label(role)


@register.filter
def money(n):
    """1069530 -> '1 069 530', isolated left-to-right so RTL text doesn't flip the digit groups."""
    try:
        n = int(n)
    except (TypeError, ValueError):
        return n
    return format_html("<bdi dir='ltr'>{}</bdi>", f"{n:,}".replace(",", " "))


@register.filter
def num(d):
    """Decimal 2.0 -> '2', 1.5 -> '1,5'."""
    try:
        f = float(d)
    except (TypeError, ValueError):
        return d
    return str(int(f)) if f == int(f) else str(f).replace(".", ",")


_ICONS = {  # simple line icons (24x24, stroke = currentColor)
    "calendar": '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/><path d="m9 15 2 2 4-4"/>',
    "user": '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 3.6-7 8-7s8 3 8 7"/>',
    "wallet": '<path d="M3 7a2 2 0 0 1 2-2h12v4"/><path d="M3 7v11a2 2 0 0 0 2 2h15V9H5a2 2 0 0 1-2-2z"/><circle cx="16" cy="14.5" r="1.3"/>',
    "book": '<path d="M4 4h11a3 3 0 0 1 3 3v13H7a3 3 0 0 1-3-3z"/><path d="M4 17a3 3 0 0 1 3-3h11"/><path d="M8 8h6"/>',
    "gift": '<rect x="3" y="8" width="18" height="4" rx="1"/><path d="M5 12v9h14v-9"/><path d="M12 8v13"/><path d="M12 8C10 4 6.5 4 6.5 6.2 6.5 8 12 8 12 8zM12 8c2-4 5.5-4 5.5-1.8C17.5 8 12 8 12 8z"/>',
    "news": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 8h6M7 12h10M7 16h10"/><rect x="15" y="7" width="3" height="2.5"/>',
    "trophy": '<path d="M8 4h8v5a4 4 0 0 1-8 0z"/><path d="M8 6H5a3 3 0 0 0 3 4M16 6h3a3 3 0 0 1-3 4"/><path d="M12 13v4M8 21h8M9 17h6"/>',
    "mail": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/>',
    "users": '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c0-3.6 2.9-6 6.5-6s6.5 2.4 6.5 6"/><circle cx="17" cy="9" r="2.6"/><path d="M16.5 14c2.8.2 5 2.3 5 5.5"/>',
    "chart": '<path d="M4 20V4M4 20h16"/><rect x="7" y="12" width="3" height="5"/><rect x="12" y="8" width="3" height="9"/><rect x="17" y="5" width="3" height="12"/>',
    "pin": '<path d="M12 21s-7-6.2-7-11.5a7 7 0 0 1 14 0C19 14.8 12 21 12 21z"/><circle cx="12" cy="9.5" r="2.5"/>',
    "userplus": '<circle cx="9" cy="8" r="4"/><path d="M2 21c0-4 3.1-7 7-7s7 3 7 7"/><path d="M19 8v6M16 11h6"/>',
    "send": '<path d="M21 3 10 14"/><path d="M21 3l-7 18-4-7-7-4z"/>',
    "phone": '<path d="M5 3h4l2 5-2.5 1.5a11 11 0 0 0 6 6L16 13l5 2v4a2 2 0 0 1-2 2A17 17 0 0 1 3 5a2 2 0 0 1 2-2z"/>',
    "check": '<path d="M5 12.5l4.5 4.5L19 7"/>',
    "eye": '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    "star": '<path d="M12 3l2.8 5.7 6.2.9-4.5 4.4 1 6.2L12 17.3 6.5 20.2l1-6.2L3 9.6l6.2-.9z"/>',
    "target": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
    "heart": '<path d="M12 20s-7.5-4.6-7.5-10.2A4.3 4.3 0 0 1 12 7a4.3 4.3 0 0 1 7.5 2.8C19.5 15.4 12 20 12 20z"/><path d="M9.5 12.5h5M12 10v5"/>',
    "hands": '<path d="M12 9.5c1.4-2.6 5-2.2 5 .6 0 2.4-5 5.4-5 5.4s-5-3-5-5.4c0-2.8 3.6-3.2 5-.6z"/><path d="M2.5 15l3.5 4.5h7.5l5.5-4"/>',
    "lock": '<rect x="4" y="10" width="16" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/><circle cx="12" cy="15.5" r="1.4"/>',
}


@register.simple_tag
def icon(name, cls=""):
    from django.utils.safestring import mark_safe
    return mark_safe(f'<svg class="{cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" '
                     f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{_ICONS[name]}</svg>')


ACH_ICONS = {"education": "book", "health": "heart", "charity": "hands", "participation": "users",
             "finance": "wallet", "other": "trophy"}


@register.simple_tag
def ach_icon(category):
    return icon(ACH_ICONS.get(category, "trophy"))


@register.simple_tag
def static_logo():
    from django.templatetags.static import static
    return static("core/logo.webp")


@register.filter
def wa_phone(phone):
    """Mauritanian number -> international digits for wa.me ('' if unusable)."""
    digits = "".join(ch for ch in str(phone or "") if ch.isdigit())
    if digits.startswith("00"):
        digits = digits[2:]
    if len(digits) == 8:
        digits = "222" + digits
    return digits if len(digits) >= 11 else ""


@register.simple_tag
def wa_link(phone, text):
    """Link that opens WhatsApp with a ready message; the officer sends it himself."""
    from urllib.parse import quote
    num = wa_phone(phone)
    return f"https://wa.me/{num}?text={quote(str(text))}" if num else ""
