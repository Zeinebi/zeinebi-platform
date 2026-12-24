import csv
import datetime
import math

from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db.models import Count, F, Q, Sum
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from . import roles
from .forms import AccountForm, DonationForm, LedgerForm, MemberForm, PaymentEditForm, PaymentForm, ProfileForm
from .models import (INSTALLMENTS_PER_YEAR, AccountFlag, Achievement, AuditLog, achievement_year_choices, achievement_years, Donation, Installment,
                     LedgerEntry, Member, Message, News, Payment, PaymentAllocation, Reminder, SubscriptionYear)
from .roles import role_required
from . import subscriptions as subs

GOALS = [
    ("🌱", "جيل واعٍ ومسؤول", "الارتقاء بالمجتمع البلاتي، وتكوين جيل شبابي مسؤول وقادر على خدمة مجتمعه ووطنه."),
    ("🌙", "المسابقات الرمضانية", "تنظيم المسابقات الرمضانية السنوية واللقاءات الشبابية، تطويراً للعمل الشبابي والمجتمعي."),
    ("🎓", "دعم التعليم", "تنظيم السقاية خلال المسابقات الوطنية، وإقامة حفلات تكريم المتفوقين في بلدية الغائرة ووادي نودر."),
]


def _ledger_all_years(qs=None):
    """All entries, without the carry-overs that repeat an earlier year's balance
    (only the first year's opening balance is real money coming in)."""
    qs = LedgerEntry.objects.all() if qs is None else qs
    if qs.values("year").distinct().count() <= 1:  # one year shown: its opening balance counts
        return qs
    first = LedgerEntry.objects.order_by("year").values_list("year", flat=True).first()
    return qs.exclude(carryover=True, year__gt=first) if first else qs


def _ledger(year=None):
    qs = LedgerEntry.objects.filter(year=year) if year else _ledger_all_years()
    rows = {k: list(qs.filter(kind=k).order_by("-amount")) for k in ("in", "out")}
    tin = sum(r.amount for r in rows["in"])
    tout = sum(r.amount for r in rows["out"])
    for k in rows:
        top = max([r.amount for r in rows[k]] or [1])
        for r in rows[k]:
            r.pct = round(r.amount * 100 / top)  # integer: the Arabic locale prints 73,3 (invalid CSS)
    return rows["in"], rows["out"], tin, tout


def paginate(request, items, per_page):
    """Page of `items` + context for core/_pagination.html (keeps the other query params)."""
    page = Paginator(items, per_page).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    params.pop("edit", None)
    qs = params.urlencode()
    return {"page": page, "page_range": page.paginator.get_elided_page_range(page.number, on_each_side=1, on_ends=1),
            "qs": qs + "&" if qs else ""}


def _visible_news(user):
    qs = News.objects.filter(published=True)
    if not (user.is_authenticated and (hasattr(user, "member") or user.is_staff)):
        return qs.filter(is_public=True)
    # subscription reminders: only for members who have not paid that installment yet
    return qs.exclude(pk__in=subs.hidden_reminder_news_ids(user))


# ---------------- public ----------------
def home(request):
    _, _, tin, tout = _ledger()
    return render(request, "core/home.html", {
        "n_members": Member.objects.filter(active=True).count(),
        "n_achievements": Achievement.objects.count(),
        "n_donors": Donation.objects.values("donor_name").distinct().count(),
        "balance": tin - tout,
        "news": _visible_news(request.user)[:3],
        "c_ach": _achievements_chart(),
    })


def _ach_year(y):
    """The year an achievement counts for: a 2025-2026 one counts for 2026 only."""
    return "2026" if y == "both" else y


def _achievements_chart():
    from . import charts as ch
    counts = dict.fromkeys(achievement_years(), 0)  # every year up to the current one
    for y in Achievement.objects.values_list("year", flat=True):
        yy = _ach_year(y)
        counts[yy] = counts.get(yy, 0) + 1
    if not any(counts.values()):
        return ""
    ys = sorted(counts)
    url = reverse("achievements")
    return ch.bars(ys, [("الإنجازات", [counts[y] for y in ys], ch.GOLD)], height=200, label="الإنجازات حسب السنة",
                   show_values=True, unit="من الإنجازات", links={y: f"{url}?y={y}" for y in ys})


VALUES = [
    ("التضامن", "يساند بعضنا بعضاً ونقف مع مجتمعنا، ونتقاسم الجهد والمسؤولية."),
    ("الشفافية", "حسابات معلنة للأعضاء، وقرارات تناقش بوضوح."),
    ("المسؤولية", "كل عضو شريك في الإنجاز، وملتزم بواجباته."),
    ("التميز", "نشجع العلم والمبادرة، ونكرم المتفوقين."),
]


def about(request):
    return render(request, "core/about.html", {"goals": GOALS, "values": VALUES})


def achievements(request):
    y = request.GET.get("y", "all")
    from django.db.models import Case, Value, When
    # newest year first ("both" counts as 2026), then the office's own order
    qs = Achievement.objects.annotate(sort_year=Case(When(year="both", then=Value("2026")), default="year")) \
        .order_by("-sort_year", "order", "id")
    years = achievement_years()
    if y in years:  # 2025-2026 achievements count for 2026
        qs = qs.filter(year__in=[y, "both"] if y == "2026" else [y])
    else:
        y = "all"
    pg = paginate(request, qs, 8)
    return render(request, "core/achievements.html",
                  {"items": pg["page"], "y": y, "years": years, "latest": years[0], **pg})


@login_required
def finance(request):
    from . import charts as ch
    from django.db.models.functions import TruncMonth
    today = timezone.localdate()
    years = sorted(set(LedgerEntry.objects.values_list("year", flat=True))
                   | set(Payment.objects.values_list("year", flat=True))
                   | set(Donation.objects.values_list("year", flat=True)) | {today.year}, reverse=True)
    sel = request.GET.get("y", "all")
    sel = int(sel) if sel.isdigit() and int(sel) in years else None
    income, expense, tin, tout = _ledger(sel)
    y = sel or today.year
    from .monthly import money_by_month
    inc_m, don_m, est_m, out_m = [0] * 12, [0] * 12, [0] * 12, [0] * 12
    for m, (real, est) in money_by_month(y).items():
        inc_m[m - 1] += real
        est_m[m - 1] += est
    for d, a in Donation.objects.filter(date__year=y).values_list("date", "amount"):
        don_m[d.month - 1] += a
    for d, a in LedgerEntry.objects.filter(kind="out", date__year=y).values_list("date", "amount"):
        out_m[d.month - 1] += a
    last = max([i for i in range(12) if inc_m[i] or don_m[i] or est_m[i] or out_m[i]] + [today.month - 1 if y == today.year else 11])
    ser = [("الاشتراكات", inc_m[:last + 1], ch.BLUE)]
    if any(est_m):
        ser.append(("اشتراكات بتاريخ تقديري", est_m[:last + 1], "#8fc1e3"))
    ser.append(("التبرعات", don_m[:last + 1], ch.GREEN))
    ser.append(("النفقات", out_m[:last + 1], ch.RED))
    return render(request, "core/finance.html", {
        "income": income, "expense": expense, "tin": tin, "tout": tout, "balance": tin - tout, "chart_year": y,
        "years": years, "sel": sel, "balance_label": f"رصيد سنة {sel}" if sel else "الرصيد الحالي",
        "c_in": ch.donut([(r.label, r.amount, ch.PALETTE[i % 8]) for i, r in enumerate(income)],
                         ch.short(tin), "الإيرادات", label="الإيرادات حسب البند", unit="أوقية", stack=True),
        "c_out": ch.donut([(r.label, r.amount, [ch.RED, "#d9822b", ch.GOLD, "#6b3a1f", "#7c5cbf", "#9aa7b3", ch.BLUE, ch.GREEN][i % 8])
                           for i, r in enumerate(expense)], ch.short(tout), "النفقات", label="النفقات حسب البند", unit="أوقية", stack=True),
        "c_month": ch.bars(MONTHS_AR[:last + 1], ser, height=280, label="الإيرادات والنفقات شهرياً", show_values=False, width=960),
        "c_month_legend": ch.legend([(n, c) for n, _, c in ser]),
        "n_estimated": Payment.objects.filter(year=y, date__isnull=True).count(),
        "n_undated": (Donation.objects.filter(year=y, date__isnull=True).count()
                      + LedgerEntry.objects.filter(year=y, kind="out", date__isnull=True).count()),
    })


def news(request):
    if request.user.is_authenticated:
        subs.maybe_run_reminders()
    archive = request.GET.get("archive") == "1"
    cutoff = timezone.now() - datetime.timedelta(days=365)
    qs = _visible_news(request.user).select_related("reminder__installment__plan")
    n_archived = qs.filter(created__lt=cutoff).count()
    qs = qs.filter(created__lt=cutoff) if archive else qs.filter(created__gte=cutoff)
    pg = paginate(request, qs, 6)
    subs.attach_my_due(pg["page"], getattr(request.user, "member", None) if request.user.is_authenticated else None)
    return render(request, "core/news.html", {"items": pg["page"], "archive": archive, "n_archived": n_archived, **pg})


# ---------------- logged in ----------------
@login_required
def dashboard(request):
    """Hub: what this user can do, by role."""
    u = request.user
    subs.maybe_run_reminders()
    ctx = {}
    m = getattr(u, "member", None)
    if m is not None:
        today = timezone.localdate()
        to_pay = []
        for plan in SubscriptionYear.objects.filter(year__lte=today.year).order_by("year"):
            to_pay += [r for r in subs.member_installments(m, plan, today) if r["state"] in ("open", "late")]
        ctx["to_pay"] = to_pay
        ctx["to_pay_total"] = sum(r["remaining"] for r in to_pay)
        news_qs = _visible_news(u).filter(is_public=False).select_related("reminder__installment__plan")
        last = list(news_qs[:1])
        subs.attach_my_due(last, m)
        ctx["last_news"] = last[0] if last else None
        ctx["last_payment"] = m.payments.order_by(F("date").desc(nulls_last=True), "-id").first()
    if roles.has_role(u, roles.ADMIN) or roles.has_role(u, roles.MEDIA):
        unhandled = Message.objects.filter(handled=False)
        if not roles.has_role(u, roles.ADMIN):
            unhandled = unhandled.exclude(kind=Message.RESET)
        ctx["unhandled"] = unhandled.count()
    if roles.has_role(u, roles.ADMIN):
        ctx["n_users"] = User.objects.filter(is_active=True).count()
        ctx["n_members"] = Member.objects.count()
    ctx["attention"] = _attention(u)
    return render(request, "core/dashboard.html", ctx)


def _attention(u):
    """What needs the officer's attention now, as small linked counters (empty for plain members)."""
    is_admin, is_fin, is_media = (roles.has_role(u, r) for r in (roles.ADMIN, roles.FINANCE, roles.MEDIA))
    items = []
    if is_admin:
        n = Message.objects.filter(handled=False, kind=Message.RESET).count()
        items.append({"label": "طلبات كلمة مرور قيد الانتظار", "value": n, "cls": "no" if n else "ok",
                      "note": "تحقق من الهوية، ثم امنح كلمة مرور مؤقتة" if n else "لا توجد طلبات",
                      "href": reverse("inbox") + "?kind=reset&state=open"})
    if is_admin or is_media:
        n = Message.objects.filter(handled=False).exclude(kind=Message.RESET).count()
        if n:
            items.append({"label": "رسائل غير معالجة", "value": n, "cls": "mid", "note": "في صندوق الوارد",
                          "href": reverse("inbox") + "?state=open"})
    if is_admin or is_fin:
        today = timezone.localdate()
        rows = _subs_rows(today.year)
        n_late = sum(1 for r in rows if r["arrears"] > 0)
        items.append({"label": f"أعضاء عليهم متأخرات {today.year}", "value": n_late, "cls": "no" if n_late else "ok",
                      "note": f"من أصل {len(rows)} من الأعضاء النشطين",
                      "href": reverse("finance_admin") + f"?year={today.year}&status=late"})
        plan = SubscriptionYear.objects.filter(year=today.year).first()
        insts = list(plan.installments.all()) if plan else []
        cur = next((i for i in insts if i.start_date <= today <= i.end_date), None)
        nxt = next((i for i in insts if i.start_date > today), None)
        if cur is None and nxt is None:  # end of the year: the first installment of the next one
            nplan = SubscriptionYear.objects.filter(year=today.year + 1).first()
            nxt = nplan.installments.first() if nplan else None
        if cur:
            unpaid = len(subs.members_by_status(cur)[1])
            items.append({"label": f"الدفعة {cur.ordinal}: عدد من لم يسددوها بعد", "value": unpaid, "cls": "mid" if unpaid else "ok",
                          "note": f"آخر أجل {cur.end_date:%d/%m/%Y}", "href": reverse("schedule_admin") + f"?year={today.year}"})
        elif nxt:
            items.append({"label": f"الدفعة {nxt.ordinal} من {nxt.plan.year} تبدأ في", "value": f"{nxt.start_date:%d/%m}", "cls": "bal",
                          "note": f"وتنتهي في {nxt.end_date:%d/%m/%Y}", "href": reverse("schedule_admin") + f"?year={nxt.plan.year}"})
    return items


@login_required
def my_space(request):
    m = getattr(request.user, "member", None)
    if m is None:
        messages.info(request, "حسابك غير مرتبط بأي عضو. يرجى أن تطلب من المدير ربطه.")
        return redirect("dashboard")
    form = ProfileForm(request.POST or None, instance=m)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "تم حفظ بياناتك بنجاح.")
        return redirect("my_space")
    subs.maybe_run_reminders()
    today = timezone.localdate()
    # a year is shown from its first day (1 January) on, never before
    years = sorted({p.year for p in m.payments.all() if p.year <= today.year} | {today.year}, reverse=True)
    summary = [{"year": y, "due": m.year_due(y), "paid": m.year_paid(y), "arrears": m.year_arrears(y),
                "inst": m.year_installments(y), "n_inst": n_installments(y)} for y in years]
    schedule = []
    for plan in SubscriptionYear.objects.filter(year=today.year):
        rows = subs.member_installments(m, plan, today)
        for r in rows:
            r["label"], r["cls"] = subs.STATE_LABELS[r["state"]]
        schedule.append({"plan": plan, "rows": rows,
                         "n_paid": sum(1 for r in rows if r["state"] == "paid"),
                         "n_left": sum(1 for r in rows if r["state"] != "paid"),
                         "to_pay": [r for r in rows if r["state"] in ("open", "late")]})
    by_year = {}
    for p in (Payment.all_objects.filter(member=m).select_related("recorded_by").prefetch_related("allocations")):
        by_year.setdefault(p.year, []).append(p)
    pay_years = [{"year": y, "rows": by_year[y]} for y in sorted(by_year, reverse=True) if y <= today.year]
    n_prepaid = sum(1 for y, ps in by_year.items() if y > today.year for p in ps if not p.cancelled)
    internal = list(_visible_news(request.user).filter(is_public=False)
                    .select_related("reminder__installment__plan")[:5])
    subs.attach_my_due(internal, m)
    from . import charts as ch
    cur = next((sc for sc in schedule if sc["plan"].year == today.year), None)
    if cur:
        n_all = len(cur["rows"])
        done = sum(1 for r in cur["rows"] if r["state"] == "paid")
        progress = {"done": done, "total": n_all, "year": today.year,
                    "ring": ch.ring(round(done * 100 / n_all) if n_all else 0, f"{done}/{n_all}", "دفعات",
                                    color=ch.GREEN if done == n_all else ch.BLUE)}
    else:
        n_all = n_installments(today.year)
        done = float(m.year_installments(today.year))
        progress = {"done": int(done), "total": n_all, "year": today.year,
                    "ring": ch.ring(round(min(done, n_all) * 100 / n_all), f"{int(done)}/{n_all}", "دفعات")}
    yrs = sorted(summary, key=lambda s: s["year"])
    ser = [("المسدد", [s["paid"] for s in yrs], ch.BLUE), ("المستحق", [s["due"] for s in yrs], "#c9d2de")]
    my_years = ch.bars([str(s["year"]) for s in yrs], ser, height=200, label="المبالغ المسددة في كل سنة")
    my_years_legend = ch.legend([(n, c) for n, _, c in ser])
    return render(request, "core/my_space.html", {
        "m": m, "form": form, "summary": summary, "pay_years": pay_years, "n_prepaid": n_prepaid,
        "saved_phone": Member.objects.values_list("phone", flat=True).get(pk=m.pk),
        "donations": m.donations.all(), "schedule": schedule,
        "internal_news": internal, "progress": progress, "my_years": my_years, "my_years_legend": my_years_legend,
        "total_arrears": sum(s["arrears"] for s in summary),
    })


def n_installments(year):
    plan = SubscriptionYear.objects.filter(year=year).first()
    return plan.installments.count() if plan else INSTALLMENTS_PER_YEAR


def _subs_rows(year):
    rows = []
    n_inst = n_installments(year)
    for m in Member.objects.filter(active=True):
        paid, due = m.year_paid(year), m.year_due(year)
        rows.append({"m": m, "inst": m.year_installments(year), "paid": paid, "due": due,
                     "arrears": max(due - paid, 0), "n_inst": n_inst,
                     "arrears_s": f"{max(due - paid, 0):,}".replace(",", " ")})
    rows.sort(key=lambda r: (-r["arrears"], r["m"].name))
    return rows


@role_required(roles.FINANCE)
def finance_admin(request):
    year = int(request.GET.get("year") or timezone.localdate().year)
    can_edit = roles.can_edit_finance(request.user)
    if request.method == "POST" and not can_edit:
        raise PermissionDenied  # the admin views the money but does not modify it
    form = PaymentForm(request.POST or None, initial={"year": year})
    if request.method == "POST" and form.is_valid():
        p = form.save(commit=False)
        p.recorded_by = request.user
        p.save()
        AuditLog.log(request.user, "تسجيل دفعة", p.member, f"{p.receipt_no} — {p.year} — {p.installments.normalize()} دفعة — {p.amount}")
        messages.success(request, f"تم تسجيل دفعة العضو {p.member} بمبلغ {p.amount:,} أوقية.".replace(",", " "))
        return redirect(f"{request.path}?year={p.year}")
    rows = _subs_rows(year)
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "all")
    shown = [r for r in rows if (not q or q in r["m"].name)
             and (status == "all" or (status == "late") == (r["arrears"] > 0))]
    income, expense, tin, tout = _ledger()
    years = sorted(set(Payment.objects.values_list("year", flat=True)) | {timezone.localdate().year})
    pg = paginate(request, shown, 15)
    return render(request, "core/finance_admin.html", {
        **pg, "n_shown": len(shown),
        "year": year, "year_s": str(year), "years": years, "rows": pg["page"], "form": form, "can_edit": can_edit, "q": q, "status": status,
        "tot_paid": sum(r["paid"] for r in rows), "tot_arrears": sum(r["arrears"] for r in rows),
        "n_late": sum(1 for r in rows if r["arrears"] > 0), "n_all": len(rows),
        "tin": tin, "tout": tout, "balance": tin - tout,
        "donations_total": Donation.objects.filter(year=year).aggregate(s=Sum("amount"))["s"] or 0,
        "recent": Payment.objects.select_related("member").order_by("-id")[:8],
        "n_undated": Payment.objects.filter(year=year, date__isnull=True).count(),
    })


def _bulk_rows(year):
    """Active members who still owe installments in `year`, with the price of each possible choice."""
    from decimal import Decimal
    plan = SubscriptionYear.objects.filter(year=year).first()
    priced = plan is not None and plan.installments.exists()
    n_inst = Decimal(n_installments(year))
    rows = []
    for m in Member.objects.filter(active=True).order_by("name"):
        done = Decimal(m.year_installments(year))
        left = n_inst - done
        if left <= 0:
            continue
        opts, u = [], Decimal("0.5")
        while u <= left:
            price = plan.amount_for_units(m, done, u) if priced else int(u * m.installment_amount)
            opts.append((str(u.normalize()), price))
            u += Decimal("0.5")
        default = "1" if left >= 1 else opts[0][0]
        rows.append({"m": m, "done": done.normalize(), "left": left.normalize(), "total": n_inst.normalize(),
                     "opts": opts, "default": default})
    return rows


@role_required(roles.FINANCE)
def bulk_payments(request):
    """Record the payments of several members at once (e.g. after a meeting): one receipt each."""
    if not roles.can_edit_finance(request.user):
        raise PermissionDenied
    from decimal import Decimal
    from django.db import transaction
    today = timezone.localdate()
    try:
        year = int(request.POST.get("year") or request.GET.get("year") or today.year)
    except ValueError:
        year = today.year
    rows = _bulk_rows(year)
    if request.method == "POST":
        by_id = {str(r["m"].pk): r for r in rows}
        picked = [by_id[i] for i in request.POST.getlist("m") if i in by_id]
        try:
            date = datetime.date.fromisoformat(request.POST.get("date", ""))
        except ValueError:
            date = None
        note = request.POST.get("note", "").strip()[:200]
        bad = [r["m"].name for r in picked if request.POST.get(f"u_{r['m'].pk}") not in dict(r["opts"])]
        if not picked:
            messages.error(request, "يرجى اختيار عضو واحد على الأقل.")
        elif date is None or date > today:
            messages.error(request, "تاريخ الدفع غير صحيح. يرجى التحقق منه.")
        elif bad:
            messages.error(request, "عدد الدفعات غير صحيح للأعضاء الآتية أسماؤهم: " + "، ".join(bad))
        else:
            total = 0
            with transaction.atomic():
                for r in picked:
                    p = Payment(member=r["m"], year=year, installments=Decimal(request.POST[f"u_{r['m'].pk}"]),
                                date=date, note=note, recorded_by=request.user)
                    p.save()
                    total += p.amount
                    AuditLog.log(request.user, "تسجيل دفعة", p.member,
                                 f"{p.receipt_no} — {p.year} — {p.installments.normalize()} دفعة — {p.amount} (تسجيل جماعي)")
            messages.success(request, f"تم تسجيل الدفعات بنجاح. عدد الأعضاء: {len(picked)}، والمجموع: {total:,} أوقية. يتوفر إيصال لكل عضو.".replace(",", " "))
            return redirect(f"{reverse('finance_admin')}?year={year}")
    years = sorted({today.year, today.year - 1, *SubscriptionYear.objects.values_list("year", flat=True)}, reverse=True)
    return render(request, "core/bulk_payments.html", {
        "rows": rows, "year": year, "years": years, "today": today,
        "date": request.POST.get("date") or today.isoformat(), "note": request.POST.get("note", ""),
        "checked": set(request.POST.getlist("m")),
    })


ROLE_ORDER = [roles.ADMIN, roles.FINANCE, roles.MEDIA, *roles.BUREAU_POSTS, roles.MEMBER]
STAFF_ROLES = {roles.ADMIN, roles.FINANCE, roles.MEDIA}


def main_role(user):
    names = set(user.groups.values_list("name", flat=True))
    return next((r for r in ROLE_ORDER if r in names), "")


def temp_password(n=10):
    import secrets
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/l/I
    return "".join(secrets.choice(alphabet) for _ in range(n))


@role_required(roles.ADMIN)
def members_admin(request):
    year = timezone.localdate().year
    editing = None
    if request.GET.get("edit"):
        editing = Member.objects.filter(pk=request.GET["edit"]).first()
    if request.method == "POST":
        editing = Member.objects.filter(pk=request.POST.get("id")).first() if request.POST.get("id") else None
        form = MemberForm(request.POST, instance=editing)
        if form.is_valid():
            changed = ", ".join(form.changed_data)
            m = form.save()
            AuditLog.log(request.user, "تعديل عضو" if editing else "إضافة عضو", m.name, changed)
            messages.success(request, f"{'تم تعديل بيانات العضو' if editing else 'تمت إضافة العضو'} {m.name}.")
            return redirect("members_admin")
    else:
        form = MemberForm(instance=editing)

    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "all")
    cat = request.GET.get("cat", "all")
    qs = Member.objects.select_related("user").all()
    if q:
        qs = qs.filter(name__icontains=q) | qs.filter(phone__icontains=q)
    if status in ("active", "inactive"):
        qs = qs.filter(active=(status == "active"))
    if cat in ("500", "1000"):
        qs = qs.filter(category=int(cat))
    qs = qs.order_by("-active", "name")
    pg = paginate(request, qs, 15)
    rows = [{"m": m, "paid": m.year_paid(year), "arrears": m.year_arrears(year) if m.active else 0}
            for m in pg["page"]]
    allm = Member.objects.all()
    return render(request, "core/members_admin.html", {
        **pg, "rows": rows, "form": form, "editing": editing, "q": q, "status": status, "cat": cat,
        "year": year, "n_shown": qs.count(),
        "n_all": allm.count(), "n_active": allm.filter(active=True).count(),
        "n_500": allm.filter(category=500).count(), "n_1000": allm.filter(category=1000).count(),
        "n_linked": allm.exclude(user=None).count(),
    })


@role_required(roles.ADMIN)
def accounts_admin(request):
    from django.contrib.auth.models import Group
    editing = None
    if request.GET.get("edit"):
        editing = User.objects.filter(pk=request.GET["edit"]).first()
    if editing and editing.is_superuser and not request.user.is_superuser:
        raise PermissionDenied

    if request.method == "POST":
        action = request.POST.get("action", "save")
        editing = User.objects.filter(pk=request.POST.get("id")).first() if request.POST.get("id") else None
        if editing and editing.is_superuser and not request.user.is_superuser:
            raise PermissionDenied
        if action == "reset" and editing:
            pw = temp_password()
            editing.set_password(pw)
            editing.save(update_fields=["password"])
            AccountFlag.require_change(editing)
            AuditLog.log(request.user, "كلمة مرور مؤقتة جديدة", editing.username)
            Message.objects.filter(kind=Message.RESET, handled=False, body__contains=f"[{editing.username}]").update(handled=True)
            request.session["new_account"] = {"username": editing.username, "password": pw, "new": False}
            return redirect(f"{request.path}?edit={editing.pk}")
        form = AccountForm(request.POST, user=editing)
        if form.is_valid():
            d = form.cleaned_data
            if editing == request.user and (d["role"] != roles.ADMIN and not request.user.is_superuser
                                            or not d["is_active"]):
                messages.error(request, "لا يمكنك إزالة دور المدير من حسابك أو إيقاف حسابك.")
                return redirect(f"{request.path}?edit={editing.pk}")
            first, _, last = d["full_name"].strip().partition(" ")
            pw = None
            if editing is None:
                pw = temp_password()
                u = User.objects.create_user(username=d["username"], password=pw)
                AccountFlag.require_change(u)
            else:
                u = editing
            u.first_name, u.last_name = first, last
            u.is_active = d["is_active"]
            u.is_staff = d["role"] in STAFF_ROLES or u.is_superuser
            u.save()
            u.groups.remove(*Group.objects.filter(name__in=ROLE_ORDER))
            u.groups.add(Group.objects.get(name=d["role"]))
            if d["role"] != roles.MEMBER:
                u.groups.add(Group.objects.get(name=roles.MEMBER))
            Member.objects.filter(user=u).exclude(pk=getattr(d["member"], "pk", None)).update(user=None)
            if d["member"]:
                d["member"].user = u
                d["member"].save(update_fields=["user"])
            AuditLog.log(request.user, "إنشاء حساب" if pw else "تعديل حساب", u.username,
                         f"الدور: {roles.label(d['role'])}، مفعل: {'نعم' if d['is_active'] else 'لا'}"
                         + (f"، العضو: {d['member']}" if d["member"] else ""))
            if pw:
                request.session["new_account"] = {"username": u.username, "password": pw, "new": True}
                return redirect(f"{request.path}?edit={u.pk}")
            messages.success(request, f"تم حفظ الحساب {u.username} بنجاح.")
            return redirect("accounts_admin")
    else:
        if editing:
            form = AccountForm(user=editing, initial={
                "username": editing.username, "full_name": editing.get_full_name(),
                "role": main_role(editing) or roles.MEMBER, "is_active": editing.is_active,
                "member": getattr(editing, "member", None)})
        else:
            form = AccountForm()

    q = request.GET.get("q", "").strip()
    role = request.GET.get("role", "all")
    qs = User.objects.prefetch_related("groups").select_related("member").order_by("-is_active", "username")
    if q:
        qs = qs.filter(username__icontains=q) | qs.filter(first_name__icontains=q) | qs.filter(last_name__icontains=q)
    if role in ROLE_ORDER:
        qs = qs.filter(groups__name=role).distinct()
    pg = paginate(request, qs, 15)
    rows = [{"u": u, "role": "مشرف تقني" if u.is_superuser else main_role(u),
             "member": getattr(u, "member", None)} for u in pg["page"]]
    allu = User.objects.all()
    counts = {r: allu.filter(groups__name=r).distinct().count() for r in ROLE_ORDER}
    return render(request, "core/accounts_admin.html", {
        **pg, "rows": rows, "form": form, "editing": editing, "q": q, "role": role,
        "n_shown": qs.count(), "n_all": allu.count(), "n_active": allu.filter(is_active=True).count(),
        "counts": counts, "roles_list": AccountForm.ROLE_CHOICES, "staff_roles": sorted(STAFF_ROLES), "bureau_posts": roles.BUREAU_POSTS,
        "new_account": request.session.pop("new_account", None),
    })


@role_required(roles.FINANCE)
def export_csv(request, what):
    year = int(request.GET.get("year") or timezone.localdate().year)
    resp = HttpResponse(content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="{what}-{year}.csv"'
    resp.write("﻿")  # BOM so Excel opens Arabic correctly
    w = csv.writer(resp)
    if what == "subscriptions":
        w.writerow(["الاسم", "الفئة", "عدد الدفعات", "المسدد", "المستحق", "المتأخرات"])
        for r in _subs_rows(year):
            w.writerow([r["m"].name, r["m"].category, r["inst"], r["paid"], r["due"], r["arrears"]])
    elif what == "ledger":
        w.writerow(["النوع", "البند", "المبلغ", "السنة المالية", "التاريخ الفعلي"])
        for e in LedgerEntry.objects.all():
            w.writerow([e.get_kind_display(), e.label, e.amount, e.year, e.date.isoformat() if e.date else "غير محدد"])
    elif what == "unpaid":
        inst = Installment.objects.select_related("plan").filter(pk=request.GET.get("inst")).first()
        if inst is None:
            return HttpResponse(status=404)
        w.writerow(["الاسم", "الهاتف", "الفئة", "الدفعة", "المبلغ", "نهاية فترة السداد"])
        for m in subs.members_by_status(inst)[1]:
            w.writerow([m.name, m.phone, m.category, f"{inst.ordinal} {inst.plan.year}", inst.amount_for(m),
                        inst.end_date.strftime("%d/%m/%Y")])
    elif what == "payments":  # full history: every payment, cancelled ones included
        w.writerow(["الإيصال", "العضو", "سنة الاشتراك", "عدد الدفعات", "المبلغ", "تاريخ الدفع الفعلي",
                    "الشهر التقديري (للإحصائيات فقط)", "مصدر التاريخ", "تاريخ التسجيل في المنصة", "المسجل", "الحالة", "ملاحظة"])
        for p in (Payment.all_objects.filter(year=year).select_related("member", "recorded_by")
                  .prefetch_related("allocations").order_by(F("date").asc(nulls_first=True), "id")):
            w.writerow([p.receipt_no, p.member.name, p.year, p.installments, p.amount,
                        p.date.isoformat() if p.date else "غير محدد", p.estimated_label,
                        "مختار (سجل قديم دون تاريخ)" if p.date_assigned else ("مسجل" if p.date else ""),
                        timezone.localtime(p.recorded_at).strftime("%Y-%m-%d %H:%M") if p.recorded_at else "",
                        p.recorded_by.username if p.recorded_by else "منقول من التقرير",
                        "ملغاة: " + p.cancel_reason if p.cancelled else "سارية", p.note])
    elif what == "donations":
        w.writerow(["المتبرع", "المبلغ", "الحملة", "السنة المالية", "التاريخ", "مصدر التاريخ"])
        for d in Donation.objects.all():
            w.writerow([d.donor_name, d.amount, d.campaign, d.year, d.date.isoformat() if d.date else "غير محدد",
                        "مختار (سجل قديم دون تاريخ)" if d.date_assigned else ("مسجل" if d.date else "")])
    else:
        return HttpResponse(status=404)
    return resp


@role_required(roles.ADMIN, roles.MEDIA)
def inbox(request):
    if request.method == "POST":
        Message.objects.filter(pk=request.POST.get("id")).update(handled=True)
        return redirect(request.get_full_path())
    qs = Message.objects.all()
    kinds = Message.KIND_CHOICES
    if not roles.has_role(request.user, roles.ADMIN):
        qs = qs.exclude(kind=Message.RESET)
        kinds = [k for k in kinds if k[0] != Message.RESET]
    kind, state = request.GET.get("kind", ""), request.GET.get("state", "")
    if kind in dict(kinds):
        qs = qs.filter(kind=kind)
    if state in ("open", "done"):
        qs = qs.filter(handled=(state == "done"))
    n_open = qs.filter(handled=False).count() if state != "done" else 0
    pg = paginate(request, qs, 10)
    return render(request, "core/inbox.html", {"items": pg["page"], "kinds": kinds, "kind": kind, "state": state,
                                               "n_open": n_open, **pg})


@role_required(roles.ADMIN)
def stats(request):
    from django.db.models.functions import TruncMonth
    today = timezone.localdate()
    n_active = Member.objects.filter(active=True).count()
    by_year = list(Payment.objects.values("year").annotate(total=Sum("amount"), n=Count("member", distinct=True)).order_by("year"))
    for r in by_year:
        r["rate"] = round(r["n"] * 100 / n_active) if n_active else 0
    by_cat = Member.objects.values("category").annotate(n=Count("id")).order_by("category")
    # payment rate per installment (current and previous schedules)
    inst_rows = []
    for plan in SubscriptionYear.objects.filter(year__lte=today.year).order_by("-year")[:2]:
        for inst in plan.installments.all():
            if inst.start_date > today:
                continue
            paid, unpaid = subs.members_by_status(inst)
            total = len(paid) + len(unpaid)
            inst_rows.append({"inst": inst, "paid": len(paid), "total": total,
                              "rate": round(len(paid) * 100 / total) if total else 0})
    # money in and out per month, last 12 months
    start = (today.replace(day=1) - datetime.timedelta(days=334)).replace(day=1)
    months = {}
    for row in Payment.objects.filter(date__gte=start).annotate(m=TruncMonth("date")).values("m").annotate(s=Sum("amount")):
        months.setdefault(row["m"], {"subs": 0, "in": 0, "out": 0})["subs"] = row["s"]
    # payments without a real date: in the estimated month of their period
    for row in (PaymentAllocation.objects.filter(month__gte=start, payment__cancelled=False)
                .values("month").annotate(s=Sum("amount"))):
        months.setdefault(row["month"], {"subs": 0, "in": 0, "out": 0})["subs"] += row["s"]
    for row in Donation.objects.filter(date__gte=start).annotate(m=TruncMonth("date")).values("m").annotate(s=Sum("amount")):
        months.setdefault(row["m"], {"subs": 0, "in": 0, "out": 0})["in"] += row["s"]
    # ledger income lines are yearly summaries (previous balance, total subscriptions...), not monthly
    # flows: counting them here would add the subscriptions twice, so only ledger expenses are used.
    for row in (LedgerEntry.objects.filter(date__gte=start, kind="out").annotate(m=TruncMonth("date"))
                .values("m").annotate(s=Sum("amount"))):
        months.setdefault(row["m"], {"subs": 0, "in": 0, "out": 0})["out"] += row["s"]
    month_rows = []
    d = start
    while d <= today:
        v = months.get(d, {"subs": 0, "in": 0, "out": 0})
        month_rows.append({"m": d, "inc": v["subs"] + v["in"], "out": v["out"]})
        d = (d + datetime.timedelta(days=32)).replace(day=1)
    top = max([max(r["inc"], r["out"]) for r in month_rows] + [1])
    for r in month_rows:
        r["pi"], r["po"] = round(r["inc"] * 100 / top), round(r["out"] * 100 / top)
    ctx = _stats_charts(today, month_rows, by_cat)
    return render(request, "core/stats.html", {
        **ctx,
        "by_year": by_year, "by_cat": by_cat, "inst_rows": inst_rows, "month_rows": month_rows,
        "n_members": Member.objects.count(), "n_active": n_active,
        "n_accounts": Member.objects.exclude(user=None).count(),
        "report_years": sorted(set(Payment.objects.values_list("year", flat=True)) | {today.year}, reverse=True)})


MONTHS_AR = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]


def _member_years():
    today = timezone.localdate()
    return sorted(set(Payment.objects.values_list("year", flat=True))
                  | set(SubscriptionYear.objects.filter(year__lte=today.year).values_list("year", flat=True))
                  | {today.year})


def _stats_charts(today, month_rows, by_cat):
    """Data + SVG for the charts of the statistics page."""
    from . import charts as ch
    y = today.year
    members = list(Member.objects.filter(active=True))
    out = {"chart_year": y}

    # 1. collection curve: cumulative subscriptions received vs expected, January -> this month
    paid_m, est_m = [0] * 12, [0] * 12
    for d, a in Payment.objects.filter(year=y, date__isnull=False).values_list("date", "amount"):
        m = 0 if d.year < y else (11 if d.year > y else d.month - 1)
        paid_m[m] += a
    for d, a in PaymentAllocation.objects.filter(year=y, payment__cancelled=False).values_list("month", "amount"):
        est_m[min(max(d.month - 1, 0), 11) if d.year == y else (0 if d.year < y else 11)] += a
    plan = SubscriptionYear.objects.filter(year=y).first()
    exp_m = [0] * 12
    if plan:
        n500 = sum(1 for m in members if m.category == 500)
        n1000 = len(members) - n500
        for inst in plan.installments.all():
            if inst.start_date.year == y:
                exp_m[inst.start_date.month - 1] += inst.amount_500 * n500 + inst.amount_1000 * n1000
    upto = today.month
    cum_paid, cum_exp, cum_all, a, b, c = [], [], [], 0, 0, 0
    for i in range(upto):
        a += paid_m[i]; b += exp_m[i]; c += paid_m[i] + est_m[i]
        cum_paid.append(a); cum_exp.append(b); cum_all.append(c)
    series = [("المحصل بتواريخ فعلية", cum_paid, ch.BLUE, False)]
    if any(est_m):
        series.insert(0, ("المحصل مع التوزيع التقديري", cum_all, "#8fc1e3", False))
        a = c
    if plan:
        series.append(("المتوقع حسب جدول الدفعات", cum_exp, ch.GOLD, True))
    out["c_collect"] = ch.lines(MONTHS_AR[:upto], series, label="منحنى التحصيل", width=960, height=300)
    out["c_collect_legend"] = ch.legend([(n, c, d) for n, _, c, d in series])
    out["collect_gap"] = max(b - a, 0) if plan else None

    # 2. member status this year, 4. arrears histogram, 5. categories
    years = _member_years()
    st = {"full": 0, "partial": 0, "none": 0, "nodue": 0}
    hist = [0, 0, 0, 0, 0]  # 0, 1, 2, 3, 4+ installments late
    col_cat = {500: 0, 1000: 0}
    for m in members:
        due, paid = m.year_due(y), m.year_paid(y)
        col_cat[m.category] = col_cat.get(m.category, 0) + paid
        if due <= 0:
            st["nodue"] += 1
        elif paid >= due:
            st["full"] += 1
        elif paid > 0:
            st["partial"] += 1
        else:
            st["none"] += 1
        arrears = sum(m.year_arrears(yy) for yy in years)
        k = math.ceil(arrears / m.installment_amount) if arrears and m.installment_amount else 0
        hist[min(k, 4)] += 1
    segs = [("مسدد بالكامل", st["full"], ch.GREEN), ("مسدد جزئياً", st["partial"], ch.GOLD),
            ("لم يسدد شيئاً", st["none"], ch.RED)]
    if st["nodue"]:
        segs.append(("لا توجد مستحقات بعد", st["nodue"], "#9aa7b3"))
    rate = round(st["full"] * 100 / len(members)) if members else 0
    out["c_status"] = ch.donut(segs, f"{rate}%", "سددوا بالكامل", label="حالة الأعضاء", unit="من الأعضاء")
    out["c_hist"] = ch.bars(["دون متأخرات", "دفعة واحدة", "دفعتان", "3 دفعات", "4 أو أكثر"],
                            [("عدد الأعضاء", hist, ch.RED)], height=220, label="توزيع المتأخرات", unit="من الأعضاء")
    out["hist_late"] = sum(hist[1:])
    cats = [c for c in by_cat]
    out["c_cat_n"] = ch.donut([(f"فئة {ch.fmt(c['category'])}", c["n"], ch.PALETTE[i]) for i, c in enumerate(cats)],
                              str(sum(c["n"] for c in cats)), "الأعضاء", label="الأعضاء حسب الفئة", size=170, unit="من الأعضاء")
    out["c_cat_amt"] = ch.donut([(f"فئة {ch.fmt(k)}", v, ch.PALETTE[i]) for i, (k, v) in enumerate(sorted(col_cat.items()))],
                                ch.short(sum(col_cat.values())), f"المحصل في {y}", label="المحصل حسب الفئة", size=170,
                                unit="أوقية")

    # 3. year comparison: subscriptions / donations / expenses
    don = dict(Donation.objects.values("year").annotate(s=Sum("amount")).values_list("year", "s"))
    exp = dict(LedgerEntry.objects.filter(kind="out").values("year").annotate(s=Sum("amount")).values_list("year", "s"))
    sub = dict(Payment.objects.values("year").annotate(s=Sum("amount")).values_list("year", "s"))
    cyears = sorted(set(sub) | set(don) | set(exp) | {today.year})[-4:]
    ser = [("الاشتراكات", [sub.get(v, 0) for v in cyears], ch.BLUE),
           ("التبرعات", [don.get(v, 0) for v in cyears], ch.GOLD),
           ("النفقات", [exp.get(v, 0) for v in cyears], ch.RED)]
    out["c_years"] = ch.bars([str(v) for v in cyears], ser, label="مقارنة السنوات")
    out["c_years_legend"] = ch.legend([(n, c) for n, _, c in ser])

    # 6. expenses by item
    rows = list(LedgerEntry.objects.filter(kind="out").values("label").annotate(s=Sum("amount")).order_by("-s")[:8])
    top = max([r["s"] for r in rows] + [1])
    for r in rows:
        r["pct"] = round(r["s"] * 100 / top)
    out["exp_items"] = rows

    # 7. cumulative net (income - expenses) over the last 12 months
    net, acc = [], 0
    for r in month_rows:
        acc += r["inc"] - r["out"]
        net.append(acc)
    out["c_net"] = ch.lines([f"{r['m']:%m/%y}" for r in month_rows], [("الصافي التراكمي", net, ch.GREEN, False)],
                            label="تطور الصافي")

    # 8. effect of reminders: members concerned vs members who paid within 14 days
    rem = list(Reminder.objects.select_related("installment__plan").order_by("-created")[:8])[::-1]
    concerned, payers, labels = [], [], []
    for r in rem:
        d0 = timezone.localtime(r.created).date()
        n = (Payment.objects.filter(year=r.installment.plan.year, date__gte=d0, date__lte=d0 + datetime.timedelta(days=14))
             .values("member").distinct().count())
        concerned.append(r.recipients)
        payers.append(min(n, r.recipients) if r.recipients else n)
        labels.append(f"{r.get_kind_display().replace('التذكير ', '')} · د{r.installment.number}")
    if rem:
        ser = [("المعنيون بالتذكير", concerned, "#9aa7b3"), ("سددوا خلال 14 يوماً", payers, ch.GREEN)]
        out["c_rem"] = ch.bars(labels, ser, height=220, label="أثر التذكيرات", unit="من الأعضاء")
        out["c_rem_legend"] = ch.legend([(n, c) for n, _, c in ser])
    return out


# ---------------------------------------------------------------------------
# Site-styled management pages (replace the Django admin for bureau officers)
# ---------------------------------------------------------------------------
from django import forms as dj_forms
from django.forms import modelform_factory
from django.utils.html import format_html


def _m(n):
    return format_html("<bdi dir='ltr'>{}</bdi>", f"{int(n or 0):,}".replace(",", " "))


def _date_widgets(*names):
    return {n: dj_forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d") for n in names}


def _sum(qs):
    return qs.aggregate(s=Sum("amount"))["s"] or 0


def _shrink_image(field, max_side=1600):
    """Resize an uploaded picture (keeps the disk quota small); converts it to JPEG."""
    from io import BytesIO
    from django.core.files.uploadedfile import InMemoryUploadedFile
    f = getattr(field, "file", None)
    if not field or not hasattr(f, "content_type"):  # nothing new uploaded
        return
    from PIL import Image, ImageOps
    img = ImageOps.exif_transpose(Image.open(f)).convert("RGB")
    img.thumbnail((max_side, max_side))
    buf = BytesIO()
    img.save(buf, "JPEG", quality=82, optimize=True)
    name = field.name.rsplit(".", 1)[0].rsplit("/", 1)[-1] + ".jpg"
    field.file = InMemoryUploadedFile(buf, "image", name, "image/jpeg", buf.tell(), None)
    field.name = name


def _date_cell(o):
    if o.date:
        return o.date.strftime("%Y-%m-%d")
    return format_html('<span class="pill brown" title="{}">غير محدد</span>', "منقول من التقرير السنوي دون تاريخ فعلي")


def _date_years(Model):
    """Financial years that have records, plus the current year (there from 1 January)."""
    ys = set(Model.objects.values_list("year", flat=True)) | {timezone.localdate().year}
    return [(str(y), str(y)) for y in sorted(ys, reverse=True)]


RESOURCES = {
    "payments": dict(
        model=Payment, title="دفعات الاشتراكات", eyebrow="المسؤول المالي", role=roles.FINANCE,
        can_edit=roles.can_edit_finance, back=("إدارة الاشتراكات", "finance_admin"),
        fields=["member", "year", "installments", "amount", "date", "note"], dates=["date"],
        search=["member__name", "note"],
        filters=[("year", "كل السنوات", lambda: [(str(y), str(y)) for y in
                  sorted(set(Payment.objects.values_list("year", flat=True)) | {timezone.localdate().year},
                         reverse=True)]),
                 ("nodate", "كل التواريخ", lambda: [("1", "دون تاريخ دفع فعلي"), ("0", "بتاريخ دفع معروف")])],
        queryset=lambda: Payment.all_objects.select_related("member", "recorded_by").prefetch_related("allocations"),
        cancel_only=True, form=PaymentEditForm,
        columns=[("الإيصال", lambda o: format_html('<a href="{}">{}</a>', reverse("receipt", args=[o.pk]), o.receipt_no), ""),
                 ("العضو", lambda o: o.member.name, ""), ("السنة", lambda o: o.year, "num"),
                 ("الدفعات", lambda o: o.installments.normalize(), "num"), ("المبلغ", lambda o: _m(o.amount), "num"),
                 ("تاريخ الدفع", lambda o: o.date.strftime("%Y-%m-%d") if o.date else
                  format_html('<span class="pill est-pill" title="{}">{}</span>',
                              "منقولة من التقرير السنوي دون تاريخ دفع فعلي؛ الشهر تقديري لتنظيم الإحصائيات",
                              o.date_label), ""),
                 ("الحالة", lambda o: format_html('<span class="pill no" title="{}">ملغاة</span>', o.cancel_reason)
                  if o.cancelled else format_html('<span class="pill ok">{}</span>', "سارية"), ""),
                 ("المسجل", lambda o: o.recorded_by.username if o.recorded_by else "—", "")],
        kpis=lambda qs: [("عدد الدفعات", qs.filter(cancelled=False).count(), "in", ""),
                         ("مجموع المبالغ", _m(_sum(qs.filter(cancelled=False))), "in", "أوقية قديمة"),
                         ("دفعات ملغاة", qs.filter(cancelled=True).count(), "out", "تبقى في السجل ولا تُحتسب")],
        before_save=lambda o, u: setattr(o, "recorded_by", o.recorded_by or u),
        help="سجّل الدفعة بعد أن يسلّمك العضو المبلغ، بتاريخ اليوم الذي دفع فيه فعلاً. يُحسب المبلغ تلقائياً من عدد الدفعات إذا تُرك فارغاً. "
             "لا يمكن تعديل تاريخ الدفع المسجل، ولا يُضاف تاريخ إلى الدفعات القديمة غير المؤرخة إلا بعد التأكد منه. "
             "لا تُحذف الدفعات، بل تُلغى الدفعة الخاطئة مع ذكر السبب وتبقى في السجل.",
    ),
    "donations": dict(
        model=Donation, title="التبرعات", eyebrow="المسؤول المالي", role=roles.FINANCE,
        can_edit=roles.can_edit_finance,
        fields=["donor_name", "member", "amount", "campaign", "year", "date"], dates=["date"], form=DonationForm,
        search=["donor_name", "campaign"],
        filters=[("y", "كل السنوات", lambda: _date_years(Donation)),
                 ("nodate", "كل التواريخ", lambda: [("1", "دون تاريخ فعلي"), ("0", "بتاريخ معروف")]),
                 ("campaign", "كل الحملات", lambda: [(c, c) for c in
                  Donation.objects.order_by("campaign").values_list("campaign", flat=True).distinct()])],
        columns=[("المتبرع", lambda o: o.donor_name, ""), ("المبلغ", lambda o: _m(o.amount), "num"),
                 ("الحملة", lambda o: o.campaign, ""), ("السنة", lambda o: o.year, "num"),
                 ("التاريخ الفعلي", _date_cell, "")],
        kpis=lambda qs: [("عدد التبرعات", qs.count(), "in", ""), ("مجموع التبرعات", _m(_sum(qs)), "in", "أوقية قديمة"),
                         ("عدد المتبرعين", qs.values("donor_name").distinct().count(), "bal", "")],
    ),
    "ledger": dict(
        model=LedgerEntry, title="الإيرادات والنفقات", eyebrow="المسؤول المالي", role=roles.FINANCE,
        can_edit=roles.can_edit_finance,
        fields=["kind", "label", "amount", "year", "date", "carryover", "note"], dates=["date"], form=LedgerForm,
        search=["label", "note"],
        filters=[("y", "كل السنوات", lambda: _date_years(LedgerEntry)),
                 ("nodate", "كل التواريخ", lambda: [("1", "دون تاريخ فعلي"), ("0", "بتاريخ معروف")]),
                 ("kind", "كل البنود", lambda: LedgerEntry.KIND_CHOICES)],
        columns=[("البند", lambda o: o.label, ""),
                 ("النوع", lambda o: format_html('<span class="pill {}">{}</span>',
                                                "ok" if o.kind == LedgerEntry.INCOME else "no", o.get_kind_display()), ""),
                 ("المبلغ", lambda o: _m(o.amount), "num"), ("السنة", lambda o: o.year, "num"),
                 ("التاريخ الفعلي", _date_cell, "")],
        kpis=lambda qs: [("الإيرادات", _m(_sum(_ledger_all_years(qs).filter(kind=LedgerEntry.INCOME))), "in", "أوقية قديمة"),
                         ("النفقات", _m(_sum(qs.filter(kind=LedgerEntry.EXPENSE))), "out", "أوقية قديمة"),
                         ("الرصيد", _m(_sum(_ledger_all_years(qs).filter(kind=LedgerEntry.INCOME))
                                       - _sum(qs.filter(kind=LedgerEntry.EXPENSE))), "bal", "أوقية قديمة")],
    ),
    "news": dict(
        model=News, title="الأخبار والإعلانات", eyebrow="المسؤول الإعلامي", role=roles.MEDIA,
        fields=["title", "body", "is_public", "published"], search=["title", "body"],
        filters=[("is_public", "العلني والداخلي", lambda: [("1", "علني"), ("0", "داخلي")]),
                 ("published", "المنشور والمسودات", lambda: [("1", "منشور"), ("0", "مسودة")])],
        columns=[("العنوان", lambda o: o.title, ""),
                 ("النوع", lambda o: format_html('<span class="pill {}">{}</span>', "ok" if o.is_public else "brown",
                                                "علني" if o.is_public else "داخلي"), ""),
                 ("الحالة", lambda o: format_html('<span class="pill {}">{}</span>', "ok" if o.published else "mid",
                                                 "منشور" if o.published else "مسودة"), ""),
                 ("التاريخ", lambda o: timezone.localtime(o.created).strftime("%Y-%m-%d"), "")],
        kpis=lambda qs: [("كل الأخبار", qs.count(), "in", ""), ("علنية", qs.filter(is_public=True).count(), "bal", ""),
                         ("داخلية", qs.filter(is_public=False).count(), "bal", "")],
        before_save=lambda o, u: setattr(o, "author", o.author or u),
        widgets={"body": dj_forms.Textarea(attrs={"rows": 7})},
        help="الخبر العلني يراه الجميع، أما الإعلان الداخلي فلا يراه إلا الأعضاء بعد تسجيل الدخول.",
    ),
    "achievements": dict(
        model=Achievement, title="الإنجازات", eyebrow="المسؤول الإعلامي", role=roles.MEDIA,
        fields=["year", "category", "text", "text_fr", "order", "image"], search=["text", "text_fr"],
        before_save=lambda o, u: _shrink_image(o.image),
        filters=[("year", "كل السنوات", achievement_year_choices),
                 ("category", "كل الأنواع", lambda: Achievement.CATEGORIES)],
        columns=[("الإنجاز", lambda o: o.text[:110] + ("…" if len(o.text) > 110 else ""), ""),
                 ("النوع", lambda o: o.get_category_display() or "—", ""),
                 ("صورة", lambda o: "📷" if o.image else "—", ""),
                 ("السنة", lambda o: o.get_year_display(), ""), ("الترتيب", lambda o: o.order, "num")],
        kpis=lambda qs: [("كل الإنجازات", qs.count(), "in", "")] +
                        [(lbl, qs.filter(year=v).count(), "bal", "") for v, lbl in achievement_year_choices()],
        widgets={"text": dj_forms.Textarea(attrs={"rows": 4}), "text_fr": dj_forms.Textarea(attrs={"rows": 3, "dir": "ltr"})},
    ),
}


@login_required
def manage(request, res):
    cfg = RESOURCES.get(res)
    if cfg is None:
        raise Http404
    if not roles.has_role(request.user, cfg["role"]):
        raise PermissionDenied
    can_edit = cfg.get("can_edit", lambda u: True)(request.user)
    Model = cfg["model"]
    Form = cfg.get("form") or modelform_factory(Model, fields=cfg["fields"],
                                                widgets={**_date_widgets(*cfg.get("dates", [])), **cfg.get("widgets", {})})
    editing = None
    obj_id = request.POST.get("id") if request.method == "POST" else request.GET.get("edit")
    if obj_id:
        editing = Model.objects.filter(pk=obj_id).first()

    if request.method == "POST":
        if not can_edit:
            raise PermissionDenied
        if request.POST.get("action") == "cancel" and editing and cfg.get("cancel_only"):
            reason = request.POST.get("reason", "").strip()
            if not reason:
                messages.error(request, "يرجى كتابة سبب الإلغاء.")
                return redirect(f"{reverse('manage', args=[res])}?edit={editing.pk}")
            editing.cancel(request.user, reason)
            AuditLog.log(request.user, "إلغاء دفعة", editing.member,
                         f"{editing.receipt_no} — {editing.amount} — السبب: {reason}")
            messages.success(request, "تم إلغاء الدفعة. ستبقى في السجل مع سبب الإلغاء، ولن تُحتسب.")
            return redirect("manage", res=res)
        if request.POST.get("action") == "delete" and editing and not cfg.get("cancel_only"):
            AuditLog.log(request.user, f"حذف من {cfg['title']}", editing,
                         "؛ ".join(f"{Model._meta.get_field(f).verbose_name}: {getattr(editing, f)}"
                                   for f in cfg["fields"] if f != "image"))
            editing.delete()
            messages.success(request, "تم حذف العنصر بنجاح.")
            return redirect("manage", res=res)
        form = Form(request.POST, request.FILES, instance=editing)
        if form.is_valid():
            changed = ", ".join(form.changed_data)
            obj = form.save(commit=False)
            if cfg.get("before_save"):
                cfg["before_save"](obj, request.user)
            obj.save()
            AuditLog.log(request.user, f"{'تعديل' if editing else 'إضافة'} — {cfg['title']}", obj, changed)
            messages.success(request, "تم حفظ التعديلات بنجاح." if editing else "تمت إضافة العنصر بنجاح.")
            return redirect("manage", res=res)
    else:
        form = Form(instance=editing)

    qs = cfg["queryset"]() if cfg.get("queryset") else Model.objects.all()
    q = request.GET.get("q", "").strip()
    if q:
        cond = Q()
        for f in cfg["search"]:
            cond |= Q(**{f + "__icontains": q})
        qs = qs.filter(cond)
    filters = []
    for name, label_all, choices in cfg.get("filters", []):
        val = request.GET.get(name, "")
        opts = [(str(v), str(lbl)) for v, lbl in choices()]
        if val and val in dict(opts) and name == "y":  # financial year
            qs = qs.filter(year=int(val))
        elif val and val in dict(opts) and name == "nodate":  # real payment date known or not
            qs = qs.filter(date__isnull=(val == "1"))
        elif val and val in dict(opts):
            field = Model._meta.get_field(name)
            qs = qs.filter(**{name: (val == "1") if field.get_internal_type() == "BooleanField" else val})
        filters.append({"name": name, "all": label_all, "options": opts, "value": val})
    pg = paginate(request, qs, 15)
    rows = [{"id": o.pk, "cells": [(fn(o), cls) for _, fn, cls in cfg["columns"]]} for o in pg["page"]]
    return render(request, "core/manage.html", {
        **pg, "cfg": cfg, "res": res, "rows": rows, "headers": [(h, c) for h, _, c in cfg["columns"]],
        "form": form, "editing": editing, "can_edit": can_edit, "q": q, "filters": filters,
        "kpis": cfg["kpis"](qs), "n_shown": qs.count(),
        "back": cfg.get("back") and (cfg["back"][0], reverse(cfg["back"][1])),
    })


# ---------------------------------------------------------------------------
# Subscription schedule and automatic reminders (finance officer and director)
# ---------------------------------------------------------------------------
INSTALLMENT_FIELDS = ["amount_500", "amount_1000", "start_date", "end_date",
                      "reminder_first", "reminder_second", "reminder_final"]


@role_required(roles.FINANCE)
def schedule_admin(request):
    from django.forms import modelformset_factory
    today = timezone.localdate()
    subs.ensure_plans(today)
    year = int(request.POST.get("year") or request.GET.get("year") or today.year)
    plan = SubscriptionYear.objects.filter(year=year).first()
    InstFormSet = modelformset_factory(Installment, fields=INSTALLMENT_FIELDS, extra=0,
                                       widgets=_date_widgets(*INSTALLMENT_FIELDS[2:]))
    here = f"{request.path}?year={year}"

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "create_year":
            try:
                new_year = int(request.POST.get("new_year", ""))
                count = int(request.POST.get("count") or INSTALLMENTS_PER_YEAR)
            except ValueError:
                messages.error(request, "يرجى إدخال سنة صحيحة وعدد دفعات صحيح.")
                return redirect(here)
            if not 2000 <= new_year <= 2100:
                messages.error(request, "السنة غير صحيحة. يرجى التحقق منها.")
                return redirect(here)
            if SubscriptionYear.objects.filter(year=new_year).exists():
                messages.info(request, f"جدول سنة {new_year} موجود مسبقاً.")
            else:
                subs.create_plan(new_year, count)
                messages.success(request, f"تم إنشاء جدول اشتراكات {new_year}. راجع التواريخ والمبالغ، ثم احفظها.")
            return redirect(f"{request.path}?year={new_year}")
        if plan is None:
            raise Http404
        if action == "settings":
            plan.auto_reminders = bool(request.POST.get("auto_reminders"))
            plan.save(update_fields=["auto_reminders"])
            try:
                subs.set_installment_count(plan, int(request.POST.get("count") or plan.installments.count()))
                messages.success(request, "تم حفظ إعدادات السنة.")
            except ValueError as e:
                messages.error(request, str(e))
            return redirect(here)
        if action == "installments":
            formset = InstFormSet(request.POST, queryset=plan.installments.all())
            if formset.is_valid():
                formset.save()
                messages.success(request, "تم حفظ تواريخ الدفعات ومبالغها.")
                return redirect(here)
            messages.error(request, "يوجد خطأ في بعض التواريخ. يرجى مراجعة الحقول المشار إليها.")
        elif action == "run":
            created = subs.run_reminders(today)
            messages.success(request, f"اكتمل التحقق. عدد التذكيرات المنشأة: {len(created)}." if created
                             else "اكتمل التحقق. لا يوجد تذكير مستحق اليوم.")
            return redirect(here)
        else:
            formset = None
    else:
        formset = None

    insts = []
    if plan is not None:
        if formset is None:
            formset = InstFormSet(queryset=plan.installments.all())
        for form in formset.forms:
            inst = form.instance
            paid, unpaid = subs.members_by_status(inst)
            state = "upcoming" if today < inst.start_date else ("open" if today <= inst.end_date else "closed")
            insts.append({"form": form, "inst": inst, "paid": paid, "unpaid": unpaid, "state": state,
                          "wa_text": f"السلام عليكم، نذكّرك بسداد الدفعة {inst.ordinal} من اشتراكات مكتب شباب منظمة بلات للتكافل "
                                     f"الاجتماعي والتنمية لسنة {inst.plan.year} قبل {inst.end_date:%d/%m/%Y}. شكراً لك.",
                          "reminders": list(inst.reminders.all()),
                          "next": subs.due_reminder_kind(inst, today)})
    log = list(Reminder.objects.filter(installment__plan=plan).select_related("installment", "news")) if plan else []
    unpaid_now = {i["inst"].pk: len(i["unpaid"]) for i in insts}
    for r in log:
        r.still_unpaid = unpaid_now.get(r.installment_id, 0)
    return render(request, "core/schedule_admin.html", {
        "group_msg": _group_message(plan, today, request),
        "year": year, "plan": plan, "formset": formset, "insts": insts, "log": log, "today": today,
        "years": list(SubscriptionYear.objects.order_by("year").values_list("year", flat=True)),
        "n_reminders": len(log), "n_recipients": sum(r.recipients for r in log),
        "n_members": Member.objects.filter(active=True).count(),
        "kind_labels": dict(Reminder.KIND_CHOICES), "next_year": max([today.year, *SubscriptionYear.objects.values_list("year", flat=True)]) + 1,
    })


def _group_message(plan, today, request):
    """Ready text for the members' WhatsApp group about the running (or next) installment.
    No names in it: the finance officer copies it and posts it himself."""
    if plan is None:
        return None
    insts = list(plan.installments.all())
    inst = next((i for i in insts if i.start_date <= today <= i.end_date), None) \
        or next((i for i in insts if i.start_date > today), None)
    if inst is None:  # end of the year: the first installment of the next one
        nplan = SubscriptionYear.objects.filter(year=plan.year + 1).first()
        inst = nplan.installments.first() if nplan else None
    if inst is None:
        return None
    plan = inst.plan
    started = inst.start_date <= today
    when = (f"فترة سدادها مفتوحة الآن، وآخر أجل لها {inst.end_date:%d/%m/%Y}." if started else
            f"تبدأ فترة سدادها في {inst.start_date:%d/%m/%Y}، وآخر أجل لها {inst.end_date:%d/%m/%Y}.")
    money = lambda n: f"{n:,}".replace(",", " ")
    text = (f"السلام عليكم ورحمة الله وبركاته،\n"
            f"تذكير من مكتب شباب منظمة بلات للتكافل الاجتماعي والتنمية:\n"
            f"الدفعة {inst.ordinal} من اشتراكات سنة {plan.year} {when}\n"
            f"قيمة الدفعة: {money(inst.amount_500)} أوقية لفئة 500، و{money(inst.amount_1000)} أوقية لفئة 1000.\n"
            f"يرجى السداد لدى المسؤول المالي. ويمكن لكل عضو متابعة حالة اشتراكه في المنصة:\n"
            f"{request.build_absolute_uri('/')}\n"
            f"شكراً لكم.")
    return {"inst": inst, "text": text}


def _cron_token():
    """Token of the external daily cron: CRON_TOKEN, or cron_token.txt next to manage.py (never in git)."""
    import os
    from django.conf import settings
    tok = os.environ.get("CRON_TOKEN", "")
    if not tok:
        f = settings.BASE_DIR / "cron_token.txt"
        if f.exists():
            tok = f.read_text(encoding="utf-8").strip()
    return tok


def cron_reminders(request, token):
    """Called once a day by an external cron service (free PythonAnywhere accounts have no
    scheduled tasks). Same job as `manage.py send_reminders`; idempotent."""
    import secrets
    expected = _cron_token()
    if len(expected) < 20 or not secrets.compare_digest(token, expected):
        raise Http404
    created = subs.run_reminders()
    from .backup import backup_db
    saved = backup_db()
    return HttpResponse(f"OK {len(created)}" + (" backup" if saved else "") + "\n", content_type="text/plain")


# ---------------------------------------------------------------------------
# Receipts, activity log, password requests, annual report, SEO
# ---------------------------------------------------------------------------
@login_required
def receipt(request, pk):
    p = Payment.all_objects.select_related("member__user", "recorded_by").filter(pk=pk).first()
    if p is None:
        raise Http404
    if not (p.member.user_id == request.user.pk or roles.has_role(request.user, roles.FINANCE)):
        raise PermissionDenied
    from .receipts import receipt_pdf
    resp = HttpResponse(receipt_pdf(p), content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="{p.receipt_no}.pdf"'
    return resp


@login_required
def my_statement(request, year):
    """The logged-in member's own yearly statement (PDF): installments, payments and totals."""
    m = getattr(request.user, "member", None)
    if m is None:
        raise PermissionDenied
    if not (2000 <= year <= timezone.localdate().year + 1):
        raise Http404
    from .statement import statement_pdf
    resp = HttpResponse(statement_pdf(m, year), content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="statement-{year}.pdf"'
    return resp


@role_required(roles.ADMIN)
def audit(request):
    qs = AuditLog.objects.select_related("user")
    who = request.GET.get("who", "")
    q = request.GET.get("q", "").strip()
    if who:
        qs = qs.filter(user__username=who)
    if q:
        qs = qs.filter(Q(action__icontains=q) | Q(target__icontains=q) | Q(details__icontains=q))
    pg = paginate(request, qs, 25)
    users = (User.objects.filter(auditlog__isnull=False).distinct().order_by("username")
             .values_list("username", flat=True))
    return render(request, "core/audit.html", {"items": pg["page"], "who": who, "q": q, "users": users,
                                               "n_shown": qs.count(), **pg})


def manifest(request):
    """Lets members add the site to their phone's home screen, with the office logo."""
    import json
    from django.templatetags.static import static
    data = {
        "name": "مكتب شباب منظمة بلات للتكافل الاجتماعي والتنمية", "short_name": "مكتب شباب بلات",
        "lang": "ar", "dir": "rtl", "start_url": "/", "scope": "/", "display": "standalone",
        "background_color": "#ffffff", "theme_color": "#0b74b0",
        "icons": [{"src": static("core/icon-192.png"), "sizes": "192x192", "type": "image/png"},
                  {"src": static("core/icon-512.png"), "sizes": "512x512", "type": "image/png"},
                  {"src": static("core/icon-maskable-512.png"), "sizes": "512x512", "type": "image/png",
                   "purpose": "maskable"}],
    }
    resp = HttpResponse(json.dumps(data, ensure_ascii=False), content_type="application/manifest+json; charset=utf-8")
    resp["Cache-Control"] = "public, max-age=86400"
    return resp


# ---------------- login with a limit on wrong passwords ----------------
LOGIN_LOCK_MINUTES = 15
LOGIN_LIMITS = (("user-ip", 5), ("user", 10), ("ip", 20))  # failed attempts allowed per 15 minutes


def client_ip(request):
    return (request.META.get("HTTP_X_REAL_IP") or request.META.get("REMOTE_ADDR") or "").strip()


def _login_keys(request):
    name = (request.POST.get("username") or "").strip().lower()[:150]
    ip = client_ip(request)
    return {"user-ip": f"login:{name}:{ip}", "user": f"login-u:{name}", "ip": f"login-ip:{ip}"}


class LoginView(auth_views.LoginView):
    """Django's login page, locked for 15 minutes after repeated wrong passwords
    (5 per account and device, 10 per account, 20 per device)."""

    def post(self, request, *args, **kwargs):
        from django.core.cache import cache
        keys = _login_keys(request)
        if any(cache.get(keys[k], 0) >= limit for k, limit in LOGIN_LIMITS):
            form = self.get_form()
            return self.render_to_response(self.get_context_data(form=form, locked=LOGIN_LOCK_MINUTES))
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        from django.core.cache import cache
        for key in _login_keys(self.request).values():
            cache.set(key, cache.get(key, 0) + 1, LOGIN_LOCK_MINUTES * 60)
        return super().form_invalid(form)

    def form_valid(self, form):
        from django.core.cache import cache
        keys = _login_keys(self.request)
        cache.delete_many([keys["user-ip"], keys["user"]])
        return super().form_valid(form)


def password_request(request):
    """No e-mail on file: the member asks the director, who gives a new temporary password."""
    from .forms import PasswordRequestForm
    form = PasswordRequestForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        key = f"pwreq-{client_ip(request)}"
        from django.core.cache import cache
        if cache.get(key, 0) >= 3:
            messages.error(request, "لقد أرسلت عدة طلبات. يرجى الانتظار قليلاً أو التواصل مع المدير مباشرة.")
            return redirect("password_request")
        cache.set(key, cache.get(key, 0) + 1, 3600)
        Message.objects.create(kind=Message.RESET, name=d["name"], phone=d["phone"],
                               body=f"طلب كلمة مرور جديدة للحساب [{d['username']}]."
                                    + (f"\n{d['note']}" if d["note"] else ""))
        messages.success(request, "وصل طلبك إلى المدير، وسيمنحك كلمة مرور مؤقتة جديدة بعد التحقق من هويتك.")
        return redirect("login")
    return render(request, "core/password_request.html", {"form": form})


@role_required(roles.FINANCE)
def annual_report(request, year):
    """Printable yearly financial report (print → PDF from the browser)."""
    rows = _subs_rows(year)
    plan = SubscriptionYear.objects.filter(year=year).first()
    insts = []
    if plan:
        for inst in plan.installments.all():
            paid, unpaid = subs.members_by_status(inst)
            insts.append({"inst": inst, "paid": len(paid), "unpaid": len(unpaid)})
    ledger_in = LedgerEntry.objects.filter(kind="in", year=year).order_by(F("date").asc(nulls_first=True), "id")
    ledger_out = LedgerEntry.objects.filter(kind="out", year=year).order_by(F("date").asc(nulls_first=True), "id")
    donations = Donation.objects.filter(year=year)
    subs_total = Payment.objects.filter(year=year).aggregate(s=Sum("amount"))["s"] or 0
    t_in, t_out, t_don = _sum(ledger_in), _sum(ledger_out), _sum(donations)
    AuditLog.log(request.user, "عرض التقرير السنوي", year)
    return render(request, "core/annual_report.html", {
        "year": year, "rows": rows, "insts": insts, "subs_total": subs_total,
        "arrears": sum(r["arrears"] for r in rows), "n_late": sum(1 for r in rows if r["arrears"] > 0),
        "ledger_in": ledger_in, "ledger_out": ledger_out, "t_in": t_in, "t_out": t_out, "t_bal": t_in - t_out,
        "donations_total": t_don, "n_donors": donations.values("donor_name").distinct().count(),
        "n_cancelled": Payment.all_objects.filter(year=year, cancelled=True).count(),
        "now": timezone.localtime(),
    })


def robots_txt(request):
    lines = ["User-agent: *", "Disallow: /manage/", "Disallow: /dashboard/", "Disallow: /me/",
             "Disallow: /admin/", "Disallow: /cron/", "Disallow: /receipt/", "Disallow: /finance/",
             f"Sitemap: {request.build_absolute_uri(reverse('sitemap'))}"]
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain")


def sitemap_xml(request):
    pages = ["home", "about", "achievements", "news"]
    last = News.objects.filter(published=True, is_public=True).order_by("-created").first()
    urls = "".join(
        f"<url><loc>{request.build_absolute_uri(reverse(n))}</loc>"
        + (f"<lastmod>{last.created:%Y-%m-%d}</lastmod>" if last and n == "news" else "") + "</url>"
        for n in pages)
    xml = f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>'
    return HttpResponse(xml, content_type="application/xml")


from django.contrib.auth.views import PasswordChangeView as _PasswordChangeView


class PasswordChange(_PasswordChangeView):
    """Site-styled password change (own template: the admin app's registration
    template would otherwise win, since admin is listed before core)."""
    template_name = "core/password_change.html"
    success_url = "/me/"

    def form_valid(self, form):
        resp = super().form_valid(form)
        AccountFlag.require_change(self.request.user, False)
        AuditLog.log(self.request.user, "تغيير كلمة المرور", self.request.user.username)
        messages.success(self.request, "تم تغيير كلمة المرور بنجاح.")
        return resp


@role_required(roles.FINANCE)
def finance_monthly(request):
    """Subscriptions month by month, from the real payment dates (never the due dates)."""
    from . import charts as ch
    from . import monthly
    today = timezone.localdate()
    years = monthly.years_available(today)
    try:
        year = int(request.GET.get("year") or today.year)
    except ValueError:
        year = today.year
    if year not in years:
        year = years[0]
    st = monthly.year_stats(year, today)
    rows = st["rows"]
    for r in rows:
        r["name"] = MONTHS_AR[r["month"] - 1]
        r["drop"] = -r["change"] if r["change"] and r["change"] < 0 else 0
        r["pct_abs"] = abs(r["pct"]) if r["pct"] is not None else None
    labels = [r["name"] for r in rows]
    ctx = {"year": year, "years": years, **st}
    if rows:
        ser = [("بتاريخ فعلي", [r["real"] for r in rows], ch.BLUE)]
        if st["total_est"]:
            ser.append(("تقديري (دفعات غير مؤرخة)", [r["estimated"] for r in rows], "#8fc1e3"))
        ctx["c_months"] = ch.bars(labels, ser, height=260, width=960, label="الاشتراكات المحصلة كل شهر",
                                  show_values=False)
        ctx["c_months_legend"] = ch.legend([(n, c) for n, _, c in ser])
        lines = [("المحصل: فعلي وتقديري (تراكمي)", [r["cum_paid"] for r in rows], ch.BLUE, False)]
        if st["total_est"]:
            lines.append(("بتواريخ فعلية فقط (تراكمي)", [r["cum_real"] for r in rows], "#6b7c8c", True))
        if st["has_plan"]:
            lines.append(("المستحق حسب جدول الدفعات (تراكمي)", [r["cum_due"] for r in rows], ch.GOLD, True))
        ctx["c_cum"] = ch.lines(labels, lines, height=280, width=960, label=f"تطور اشتراكات {year}")
        ctx["c_cum_legend"] = ch.legend([(n, c, d) for n, _, c, d in lines])
        ser = [("في الموعد", [r["ok"] for r in rows], ch.GREEN)]
        if any(r["ok_est"] for r in rows):
            ser.append(("في الموعد حسب التقدير", [r["ok_est"] for r in rows], "#8fd1ae"))
        ser.append(("متأخرون", [r["late"] for r in rows], ch.RED))
        if any(r["unknown"] for r in rows):
            ser.append(("غير معروف", [r["unknown"] for r in rows], "#9aa7b3"))
        ctx["c_status"] = ch.bars(labels, ser, height=240, width=960, label="حالة الأعضاء في نهاية كل شهر", unit="من الأعضاء")
        ctx["c_status_legend"] = ch.legend([(n, c) for n, _, c in ser])
    return render(request, "core/finance_monthly.html", ctx)
