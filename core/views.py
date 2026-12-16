import csv

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db.models import Count, Q, Sum
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from . import roles
from .forms import AccountForm, MemberForm, ContactForm, PaymentForm, ProfileForm
from .models import (INSTALLMENTS_PER_YEAR, Achievement, Donation, Installment, LedgerEntry, Member, Message,
                     News, Payment, Reminder, SubscriptionYear)
from .roles import role_required
from . import subscriptions as subs

GOALS = [
    ("🌱", "جيل واعٍ ومسؤول", "الرفع من شأن المجتمع البلاتي وتكوين جيل شبابي مسؤول وقادر على خدمة مجتمعه ووطنه."),
    ("🌙", "المسابقات الرمضانية", "تنظيم المسابقات الرمضانية السنوية واللقاءات الشبابية لتطوير العمل الشبابي والمجتمعي."),
    ("🎓", "دعم التعليم", "تنظيم السقاية للمسابقات الوطنية وحفلات تكريم المتفوقين ببلدية الغائرة ووادي نودر."),
]


def _ledger():
    rows = {k: list(LedgerEntry.objects.filter(kind=k).order_by("-amount")) for k in ("in", "out")}
    tin = sum(r.amount for r in rows["in"])
    tout = sum(r.amount for r in rows["out"])
    for k in rows:
        top = max([r.amount for r in rows[k]] or [1])
        for r in rows[k]:
            r.pct = round(r.amount * 100 / top, 1)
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
    })


VALUES = [
    ("التضامن", "نقف مع بعضنا ومع مجتمعنا، ونتقاسم الجهد والمسؤولية."),
    ("الشفافية", "حسابات معلنة للأعضاء، وقرارات تُناقش بوضوح."),
    ("المسؤولية", "كل عضو شريك في الإنجاز وملتزم بواجباته."),
    ("التميّز", "نشجّع العلم والمبادرة، ونكرّم المتفوقين."),
]


def about(request):
    return render(request, "core/about.html", {"goals": GOALS, "values": VALUES})


def achievements(request):
    y = request.GET.get("y", "all")
    qs = Achievement.objects.all()
    if y in ("2025", "2026"):
        qs = qs.filter(year__in=[y, "both"])
    pg = paginate(request, qs, 8)
    return render(request, "core/achievements.html", {"items": pg["page"], "y": y, **pg})


@login_required
def finance(request):
    income, expense, tin, tout = _ledger()
    return render(request, "core/finance.html", {
        "income": income, "expense": expense, "tin": tin, "tout": tout, "balance": tin - tout})


def news(request):
    if request.user.is_authenticated:
        subs.maybe_run_reminders()
    pg = paginate(request, _visible_news(request.user).select_related("reminder__installment__plan"), 6)
    subs.attach_my_due(pg["page"], getattr(request.user, "member", None) if request.user.is_authenticated else None)
    return render(request, "core/news.html", {"items": pg["page"], **pg})


def contact(request):
    form = ContactForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "شكراً! وصلت رسالتك وسيتواصل معك المكتب.")
        return redirect("contact")
    return render(request, "core/contact.html", {"form": form})


# ---------------- logged in ----------------
@login_required
def dashboard(request):
    """Hub: what this user can do, by role."""
    u = request.user
    subs.maybe_run_reminders()
    ctx = {}
    if roles.has_role(u, roles.ADMIN) or roles.has_role(u, roles.MEDIA):
        ctx["unhandled"] = Message.objects.filter(handled=False).count()
    if roles.has_role(u, roles.ADMIN):
        ctx["n_users"] = User.objects.filter(is_active=True).count()
        ctx["n_members"] = Member.objects.count()
    return render(request, "core/dashboard.html", ctx)


@login_required
def my_space(request):
    m = getattr(request.user, "member", None)
    if m is None:
        messages.info(request, "حسابك غير مرتبط بعضو. اطلب من المدير ربطه.")
        return redirect("dashboard")
    form = ProfileForm(request.POST or None, instance=m)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "تم حفظ بياناتك.")
        return redirect("my_space")
    subs.maybe_run_reminders()
    today = timezone.localdate()
    years = sorted({p.year for p in m.payments.all()} | {today.year}, reverse=True)
    summary = [{"year": y, "due": m.year_due(y), "paid": m.year_paid(y), "arrears": m.year_arrears(y),
                "inst": m.year_installments(y), "n_inst": n_installments(y)} for y in years]
    # installments of the current year (and next year's once its schedule exists)
    schedule = []
    for plan in SubscriptionYear.objects.filter(year__in=[today.year, today.year + 1]).order_by("year"):
        rows = subs.member_installments(m, plan, today)
        if plan.year > today.year and all(r["state"] == "upcoming" for r in rows) and today.month < 12:
            continue
        for r in rows:
            r["label"], r["cls"] = subs.STATE_LABELS[r["state"]]
        schedule.append({"plan": plan, "rows": rows,
                         "n_paid": sum(1 for r in rows if r["state"] == "paid"),
                         "n_left": sum(1 for r in rows if r["state"] != "paid"),
                         "to_pay": [r for r in rows if r["state"] in ("open", "late")]})
    internal = list(_visible_news(request.user).filter(is_public=False)
                    .select_related("reminder__installment__plan")[:5])
    subs.attach_my_due(internal, m)
    return render(request, "core/my_space.html", {
        "m": m, "form": form, "summary": summary, "payments": m.payments.all(),
        "donations": m.donations.all(), "schedule": schedule,
        "internal_news": internal,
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
                     "arrears": max(due - paid, 0), "n_inst": n_inst})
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
        messages.success(request, f"سُجّلت دفعة {p.member} بمبلغ {p.amount:,}".replace(",", " "))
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
        "year": year, "years": years, "rows": pg["page"], "form": form, "can_edit": can_edit, "q": q, "status": status,
        "tot_paid": sum(r["paid"] for r in rows), "tot_arrears": sum(r["arrears"] for r in rows),
        "n_late": sum(1 for r in rows if r["arrears"] > 0), "n_all": len(rows),
        "tin": tin, "tout": tout, "balance": tin - tout,
        "donations_total": Donation.objects.filter(date__year=year).aggregate(s=Sum("amount"))["s"] or 0,
        "recent": Payment.objects.select_related("member")[:8],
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
            m = form.save()
            messages.success(request, f"{'عُدّل' if editing else 'أُضيف'} العضو {m.name}.")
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
            request.session["new_account"] = {"username": editing.username, "password": pw, "new": False}
            return redirect(f"{request.path}?edit={editing.pk}")
        form = AccountForm(request.POST, user=editing)
        if form.is_valid():
            d = form.cleaned_data
            if editing == request.user and (d["role"] != roles.ADMIN and not request.user.is_superuser
                                            or not d["is_active"]):
                messages.error(request, "لا يمكنك إزالة دور المدير عن حسابك أو إيقافه.")
                return redirect(f"{request.path}?edit={editing.pk}")
            first, _, last = d["full_name"].strip().partition(" ")
            pw = None
            if editing is None:
                pw = temp_password()
                u = User.objects.create_user(username=d["username"], password=pw)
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
            if pw:
                request.session["new_account"] = {"username": u.username, "password": pw, "new": True}
                return redirect(f"{request.path}?edit={u.pk}")
            messages.success(request, f"حُفظ الحساب {u.username}.")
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
        w.writerow(["الاسم", "الفئة", "عدد الدفعات", "المدفوع", "المستحق", "المتأخرات"])
        for r in _subs_rows(year):
            w.writerow([r["m"].name, r["m"].category, r["inst"], r["paid"], r["due"], r["arrears"]])
    elif what == "ledger":
        w.writerow(["النوع", "البند", "المبلغ", "التاريخ"])
        for e in LedgerEntry.objects.all():
            w.writerow([e.get_kind_display(), e.label, e.amount, e.date])
    elif what == "donations":
        w.writerow(["المتبرع", "المبلغ", "الحملة", "التاريخ"])
        for d in Donation.objects.all():
            w.writerow([d.donor_name, d.amount, d.campaign, d.date])
    else:
        return HttpResponse(status=404)
    return resp


@role_required(roles.ADMIN, roles.MEDIA)
def inbox(request):
    if request.method == "POST":
        Message.objects.filter(pk=request.POST.get("id")).update(handled=True)
        return redirect("inbox")
    pg = paginate(request, Message.objects.all(), 10)
    return render(request, "core/inbox.html", {"items": pg["page"], **pg})


@role_required(roles.ADMIN)
def stats(request):
    by_year = Payment.objects.values("year").annotate(total=Sum("amount"), n=Count("member", distinct=True)).order_by("year")
    by_cat = Member.objects.values("category").annotate(n=Count("id")).order_by("category")
    return render(request, "core/stats.html", {"by_year": by_year, "by_cat": by_cat,
                                               "n_members": Member.objects.count(),
                                               "n_accounts": Member.objects.exclude(user=None).count()})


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


RESOURCES = {
    "payments": dict(
        model=Payment, title="دفعات الاشتراكات", eyebrow="مسؤول المالية", role=roles.FINANCE,
        can_edit=roles.can_edit_finance, back=("تسيير الاشتراكات", "finance_admin"),
        fields=["member", "year", "installments", "amount", "date", "note"], dates=["date"],
        search=["member__name", "note"],
        filters=[("year", "كل السنوات", lambda: [(str(y), str(y)) for y in
                  sorted(set(Payment.objects.values_list("year", flat=True)), reverse=True)])],
        columns=[("العضو", lambda o: o.member.name, ""), ("السنة", lambda o: o.year, "num"),
                 ("الدفعات", lambda o: o.installments.normalize(), "num"), ("المبلغ", lambda o: _m(o.amount), "num"),
                 ("التاريخ", lambda o: o.date.strftime("%Y-%m-%d"), ""),
                 ("سجّلها", lambda o: o.recorded_by.username if o.recorded_by else "—", "")],
        kpis=lambda qs: [("عدد الدفعات", qs.count(), "in", ""), ("مجموع المبالغ", _m(_sum(qs)), "in", "أوقية قديمة")],
        before_save=lambda o, u: setattr(o, "recorded_by", o.recorded_by or u),
        help="سجّل الدفعة بعد أن يسلّمك العضو المبلغ. يُحسب المبلغ تلقائياً من عدد الدفعات إذا تُرك فارغاً.",
    ),
    "donations": dict(
        model=Donation, title="التبرعات", eyebrow="مسؤول المالية", role=roles.FINANCE,
        can_edit=roles.can_edit_finance,
        fields=["donor_name", "member", "amount", "campaign", "date"], dates=["date"],
        search=["donor_name", "campaign"],
        filters=[("campaign", "كل الحملات", lambda: [(c, c) for c in
                  Donation.objects.order_by("campaign").values_list("campaign", flat=True).distinct()])],
        columns=[("المتبرع", lambda o: o.donor_name, ""), ("المبلغ", lambda o: _m(o.amount), "num"),
                 ("الحملة", lambda o: o.campaign, ""), ("التاريخ", lambda o: o.date.strftime("%Y-%m-%d"), "")],
        kpis=lambda qs: [("عدد التبرعات", qs.count(), "in", ""), ("مجموع التبرعات", _m(_sum(qs)), "in", "أوقية قديمة"),
                         ("عدد المتبرعين", qs.values("donor_name").distinct().count(), "bal", "")],
    ),
    "ledger": dict(
        model=LedgerEntry, title="المداخيل والمصاريف", eyebrow="مسؤول المالية", role=roles.FINANCE,
        can_edit=roles.can_edit_finance,
        fields=["kind", "label", "amount", "date", "note"], dates=["date"],
        search=["label", "note"],
        filters=[("kind", "كل البنود", lambda: LedgerEntry.KIND_CHOICES)],
        columns=[("البند", lambda o: o.label, ""),
                 ("النوع", lambda o: format_html('<span class="pill {}">{}</span>',
                                                "ok" if o.kind == LedgerEntry.INCOME else "no", o.get_kind_display()), ""),
                 ("المبلغ", lambda o: _m(o.amount), "num"), ("التاريخ", lambda o: o.date.strftime("%Y-%m-%d"), "")],
        kpis=lambda qs: [("المداخيل", _m(_sum(qs.filter(kind=LedgerEntry.INCOME))), "in", "أوقية قديمة"),
                         ("المصاريف", _m(_sum(qs.filter(kind=LedgerEntry.EXPENSE))), "out", "أوقية قديمة"),
                         ("الرصيد", _m(_sum(qs.filter(kind=LedgerEntry.INCOME)) - _sum(qs.filter(kind=LedgerEntry.EXPENSE))), "bal", "أوقية قديمة")],
    ),
    "news": dict(
        model=News, title="الأخبار والإعلانات", eyebrow="مسؤول الإعلام", role=roles.MEDIA,
        fields=["title", "body", "is_public", "published"], search=["title", "body"],
        filters=[("is_public", "العلني والداخلي", lambda: [("1", "علني"), ("0", "داخلي")]),
                 ("published", "المنشور والمسودّات", lambda: [("1", "منشور"), ("0", "مسودّة")])],
        columns=[("العنوان", lambda o: o.title, ""),
                 ("النوع", lambda o: format_html('<span class="pill {}">{}</span>', "ok" if o.is_public else "brown",
                                                "علني" if o.is_public else "داخلي"), ""),
                 ("الحالة", lambda o: format_html('<span class="pill {}">{}</span>', "ok" if o.published else "mid",
                                                 "منشور" if o.published else "مسودّة"), ""),
                 ("التاريخ", lambda o: timezone.localtime(o.created).strftime("%Y-%m-%d"), "")],
        kpis=lambda qs: [("كل الأخبار", qs.count(), "in", ""), ("علنية", qs.filter(is_public=True).count(), "bal", ""),
                         ("داخلية", qs.filter(is_public=False).count(), "bal", "")],
        before_save=lambda o, u: setattr(o, "author", o.author or u),
        widgets={"body": dj_forms.Textarea(attrs={"rows": 7})},
        help="الخبر العلني يراه الجميع، والإعلان الداخلي يراه الأعضاء فقط بعد الدخول.",
    ),
    "achievements": dict(
        model=Achievement, title="المنجزات", eyebrow="مسؤول الإعلام", role=roles.MEDIA,
        fields=["year", "text", "text_fr", "order"], search=["text", "text_fr"],
        filters=[("year", "كل السنوات", lambda: Achievement.YEAR_CHOICES)],
        columns=[("الإنجاز", lambda o: o.text[:110] + ("…" if len(o.text) > 110 else ""), ""),
                 ("السنة", lambda o: o.get_year_display(), ""), ("الترتيب", lambda o: o.order, "num")],
        kpis=lambda qs: [("كل المنجزات", qs.count(), "in", "")] +
                        [(lbl, qs.filter(year=v).count(), "bal", "") for v, lbl in Achievement.YEAR_CHOICES],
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
    Form = modelform_factory(Model, fields=cfg["fields"],
                             widgets={**_date_widgets(*cfg.get("dates", [])), **cfg.get("widgets", {})})
    editing = None
    obj_id = request.POST.get("id") if request.method == "POST" else request.GET.get("edit")
    if obj_id:
        editing = Model.objects.filter(pk=obj_id).first()

    if request.method == "POST":
        if not can_edit:
            raise PermissionDenied
        if request.POST.get("action") == "delete" and editing:
            editing.delete()
            messages.success(request, "حُذف العنصر.")
            return redirect("manage", res=res)
        form = Form(request.POST, instance=editing)
        if form.is_valid():
            obj = form.save(commit=False)
            if cfg.get("before_save"):
                cfg["before_save"](obj, request.user)
            obj.save()
            messages.success(request, "حُفظت التعديلات." if editing else "أُضيف العنصر.")
            return redirect("manage", res=res)
    else:
        form = Form(instance=editing)

    qs = Model.objects.all()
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
        if val and val in dict(opts):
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
                messages.error(request, "أدخل سنة وعدد دفعات صحيحين.")
                return redirect(here)
            if not 2000 <= new_year <= 2100:
                messages.error(request, "سنة غير صحيحة.")
                return redirect(here)
            if SubscriptionYear.objects.filter(year=new_year).exists():
                messages.info(request, f"جدول سنة {new_year} موجود مسبقاً.")
            else:
                subs.create_plan(new_year, count)
                messages.success(request, f"أُنشئ جدول اشتراكات {new_year}. راجع التواريخ والمبالغ ثم احفظ.")
            return redirect(f"{request.path}?year={new_year}")
        if plan is None:
            raise Http404
        if action == "settings":
            plan.auto_reminders = bool(request.POST.get("auto_reminders"))
            plan.save(update_fields=["auto_reminders"])
            try:
                subs.set_installment_count(plan, int(request.POST.get("count") or plan.installments.count()))
                messages.success(request, "حُفظت إعدادات السنة.")
            except ValueError as e:
                messages.error(request, str(e))
            return redirect(here)
        if action == "installments":
            formset = InstFormSet(request.POST, queryset=plan.installments.all())
            if formset.is_valid():
                formset.save()
                messages.success(request, "حُفظت تواريخ الدفعات ومبالغها.")
                return redirect(here)
            messages.error(request, "يوجد خطأ في بعض التواريخ، راجع الحقول المؤشّرة.")
        elif action == "run":
            created = subs.run_reminders(today)
            messages.success(request, f"تم الفحص: أُنشئ {len(created)} تذكير." if created
                             else "تم الفحص: لا يوجد تذكير مستحق اليوم.")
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
                          "reminders": list(inst.reminders.all()),
                          "next": subs.due_reminder_kind(inst, today)})
    log = list(Reminder.objects.filter(installment__plan=plan).select_related("installment", "news")) if plan else []
    unpaid_now = {i["inst"].pk: len(i["unpaid"]) for i in insts}
    for r in log:
        r.still_unpaid = unpaid_now.get(r.installment_id, 0)
    return render(request, "core/schedule_admin.html", {
        "year": year, "plan": plan, "formset": formset, "insts": insts, "log": log, "today": today,
        "years": list(SubscriptionYear.objects.order_by("year").values_list("year", flat=True)),
        "n_reminders": len(log), "n_recipients": sum(r.recipients for r in log),
        "n_members": Member.objects.filter(active=True).count(),
        "kind_labels": dict(Reminder.KIND_CHOICES), "next_year": max([today.year, *SubscriptionYear.objects.values_list("year", flat=True)]) + 1,
    })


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
    return HttpResponse(f"OK {len(created)}\n", content_type="text/plain")


from django.contrib.auth.views import PasswordChangeView as _PasswordChangeView


class PasswordChange(_PasswordChangeView):
    """Site-styled password change (own template: the admin app's registration
    template would otherwise win, since admin is listed before core)."""
    template_name = "core/password_change.html"
    success_url = "/me/"

    def form_valid(self, form):
        messages.success(self.request, "تم تغيير كلمة المرور بنجاح.")
        return super().form_valid(form)
