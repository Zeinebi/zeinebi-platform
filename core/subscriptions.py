"""Payment schedule, per-member installment status and automatic reminders.

The database is the only source of truth: an installment counts as paid when the
member's recorded payments for that year cover it (Payment.installments, summed).
Reminders are internal announcements (News, is_public=False) linked to one
installment; who sees them is decided at display time from the payments, so a
reminder disappears for a member as soon as their payment is recorded.
"""
import datetime
from decimal import Decimal

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from .models import (INSTALLMENTS_PER_YEAR, MONTHS_PER_INSTALLMENT, Installment, Member, News,
                     Reminder, SubscriptionYear)

FINAL_GRACE_DAYS = 7  # a missed final reminder is still created up to a week after the deadline


# ---------------- schedule ----------------
def _add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    return d.replace(year=d.year + y, month=m + 1, day=1)


def default_installment_dates(year, number, count):
    """Default period of installment `number` of `count`: the year split in equal
    periods; it can be paid at any time during its whole period (e.g. 3 installments:
    01/01-30/04, 01/05-31/08, 01/09-31/12); reminders at the start, 10 days and
    3 days before the deadline. The last installment always ends on 31/12."""
    months = max(12 // count, 1)
    start = datetime.date(year, 1 + (number - 1) * months, 1) if (number - 1) * months < 12 \
        else datetime.date(year, 12, 1)
    end = _add_months(start, months) - datetime.timedelta(days=1)
    if number >= count or end.year > year:
        end = datetime.date(year, 12, 31)
    return dict(start_date=start, end_date=end, reminder_first=start,
                reminder_second=end - datetime.timedelta(days=10),
                reminder_final=end - datetime.timedelta(days=3))


def create_plan(year, count=INSTALLMENTS_PER_YEAR, auto_reminders=True):
    """Create the schedule of `year` with default dates and amounts (category x months)."""
    with transaction.atomic():
        plan, created = SubscriptionYear.objects.get_or_create(year=year, defaults={"auto_reminders": auto_reminders})
        if created:
            set_installment_count(plan, count)
    return plan


def set_installment_count(plan, count):
    """Add default installments or remove the last ones (never one that has reminders)."""
    count = max(1, min(int(count), 12))
    months = max(12 // count, 1)
    existing = list(plan.installments.order_by("number"))
    for inst in existing[count:]:
        if inst.reminders.exists():
            raise ValueError(f"لا يمكن حذف الدفعة {inst.ordinal}: أُنشئت لها تذكيرات.")
    for inst in existing[count:]:
        inst.delete()
    for n in range(len(existing) + 1, count + 1):
        Installment.objects.create(plan=plan, number=n, amount_500=500 * months, amount_1000=1000 * months,
                                   **default_installment_dates(plan.year, n, count))


def ensure_plans(today=None):
    """The current year always has a schedule; next year's is prepared from 1 December
    so the bureau can adjust it before it starts."""
    today = today or timezone.localdate()
    years = [today.year] + ([today.year + 1] if today.month == 12 else [])
    return [create_plan(y) for y in years if not SubscriptionYear.objects.filter(year=y).exists()]


# ---------------- estimated months (payments without a real date) ----------------
def period_months(year):
    """[(period number, first day of its first month)] for `year`: from its schedule, or the
    default 3 periods of 4 months (January, May, September) when the year has none."""
    plan = SubscriptionYear.objects.filter(year=year).first()
    insts = list(plan.installments.order_by("number")) if plan else []
    if insts:
        return [(i.number, i.start_date.replace(day=1)) for i in insts]
    n = INSTALLMENTS_PER_YEAR
    return [(k, default_installment_dates(year, k, n)["start_date"]) for k in range(1, n + 1)]


def rebuild_allocations(member_id, year):
    """Recompute the estimated months of `member`'s payments of `year` that have no real date.

    The member's payments cover the periods in the order they were recorded; an undated payment
    is split over the periods it covers, each share in the first month of its period. Payments
    with a real date are counted on that date and get no estimate; cancelled ones get nothing."""
    from .models import Payment, PaymentAllocation
    PaymentAllocation.objects.filter(payment__member_id=member_id, year=year).delete()
    periods = period_months(year)
    if not periods:
        return []
    done, rows = Decimal(0), []
    for p in Payment.objects.filter(member_id=member_id, year=year).order_by("id"):
        start, end = done, done + Decimal(p.installments)
        done = end
        if p.date is not None or end <= start:
            continue
        shares = []
        for idx, (num, month) in enumerate(periods):
            lo, hi = Decimal(idx), Decimal(idx + 1)
            if idx == len(periods) - 1:
                hi = max(hi, end)  # more than the year's periods: the rest goes to the last one
            u = min(end, hi) - max(start, lo)
            if u > 0:
                shares.append((num, month, u))
        total_u, left = end - start, p.amount
        for i, (num, month, u) in enumerate(shares):
            amt = left if i == len(shares) - 1 else int(round(p.amount * u / total_u))
            left -= amt
            rows.append(PaymentAllocation(payment=p, year=year, period=num, units=u, amount=amt, month=month))
    PaymentAllocation.objects.bulk_create(rows)
    return rows


def rebuild_all_allocations(year=None):
    from .models import Payment
    pairs = Payment.all_objects.values_list("member_id", "year").distinct()
    if year:
        pairs = pairs.filter(year=year)
    n = 0
    for member_id, y in set(pairs):
        n += len(rebuild_allocations(member_id, y))
    return n


# ---------------- member status ----------------
def paid_units(member, year):
    return member.year_installments(year)


def member_installments(member, plan, today=None):
    """Status of each installment of `plan` for `member`.

    state: paid | partial | open (period running) | late (deadline passed) | upcoming"""
    today = today or timezone.localdate()
    units = paid_units(member, plan.year)
    rows = []
    for idx, inst in enumerate(plan.installments.all()):
        covered = min(max(units - idx, Decimal(0)), Decimal(1))
        amount = inst.amount_for(member)
        remaining = int(round(amount * (1 - covered)))
        if covered >= 1:
            state = "paid"
        elif today < inst.start_date:
            state = "upcoming"
        elif today > inst.end_date:
            state = "late"
        else:
            state = "open"
        rows.append({"inst": inst, "amount": amount, "remaining": remaining, "covered": covered,
                     "partial": 0 < covered < 1, "state": state})
    return rows


STATE_LABELS = {"paid": ("مسددة", "ok"), "open": ("مستحقة", "mid"), "late": ("متأخرة", "no"),
                "upcoming": ("لم تبدأ بعد", "brown")}


def _units_annotation(year):
    return Coalesce(Sum("payments__installments", filter=Q(payments__year=year, payments__cancelled=False)),
                    Value(Decimal(0)), output_field=DecimalField(max_digits=6, decimal_places=1))


def members_by_status(inst):
    """(paid, unpaid) active members for installment `inst` (paid = fully covered)."""
    index = list(inst.plan.installments.values_list("pk", flat=True)).index(inst.pk) + 1
    qs = Member.objects.filter(active=True).annotate(units=_units_annotation(inst.plan.year))
    return list(qs.filter(units__gte=index).order_by("name")), list(qs.filter(units__lt=index).order_by("name"))


def installment_index(inst):
    return list(inst.plan.installments.values_list("pk", flat=True)).index(inst.pk) + 1


# ---------------- reminders ----------------
def due_reminder_kind(inst, today):
    """The reminder kind that should exist today for `inst`, or None.

    Each reminder is valid from its date until the next reminder's date (the final
    one until a week after the deadline); a reminder whose window passed while the
    task was not running is skipped instead of being posted late."""
    sched = [(k, d) for k, d in ((Reminder.FIRST, inst.reminder_first), (Reminder.SECOND, inst.reminder_second),
                                 (Reminder.FINAL, inst.reminder_final)) if d]
    for i, (kind, d) in enumerate(sched):
        until = sched[i + 1][1] if i + 1 < len(sched) else max(inst.end_date, d) + datetime.timedelta(days=FINAL_GRACE_DAYS)
        if d <= today < until:
            return kind
    return None


def reminder_text(inst, kind):
    year, ordinal, end = inst.plan.year, inst.ordinal, inst.end_date.strftime("%d/%m/%Y")
    if kind == Reminder.FIRST:
        return ("تذكير بالاشتراكات",
                f"بدأت فترة سداد الدفعة {ordinal} من اشتراكات سنة {year}.\n"
                f"نذكّر الأعضاء بضرورة سدادها لدى المسؤول المالي قبل {end}.")
    if kind == Reminder.SECOND:
        return ("تذكير ثانٍ بالاشتراكات",
                f"نذكّر الأعضاء الذين لم يسددوا بعدُ الدفعة {ordinal} من اشتراكات سنة {year} "
                f"بضرورة سدادها قبل انتهاء الفترة المحددة في {end}.")
    return ("تذكير أخير بالاشتراكات",
            f"تذكير أخير: تنتهي فترة سداد الدفعة {ordinal} من اشتراكات سنة {year} في {end}.\n"
            "يرجى من الأعضاء الذين لم يسددوا بعدُ المبادرة إلى السداد لدى المسؤول المالي.")


def create_reminder(inst, kind, now=None):
    """Create reminder `kind` for `inst` once. Returns the Reminder, or None if it
    already exists or nobody is concerned."""
    if Reminder.objects.filter(installment=inst, kind=kind).exists():
        return None
    _, unpaid = members_by_status(inst)
    if not unpaid:
        return None
    title, body = reminder_text(inst, kind)
    now = now or timezone.now()
    try:
        with transaction.atomic():
            news = News.objects.create(title=title, body=body, is_public=False, published=True, created=now)
            return Reminder.objects.create(installment=inst, kind=kind, news=news, created=now,
                                           recipients=len(unpaid))
    except IntegrityError:  # created meanwhile by a concurrent run: the news is rolled back
        return None


def run_reminders(today=None, log=None):
    """Daily job: prepare schedules, then create the reminders that are due. Safe to run
    any number of times (each reminder exists at most once)."""
    today = today or timezone.localdate()
    log = log or (lambda msg: None)
    for plan in ensure_plans(today):
        log(f"تم إنشاء جدول اشتراكات {plan.year} بالإعدادات الافتراضية.")
    created = []
    for plan in SubscriptionYear.objects.filter(auto_reminders=True).prefetch_related("installments"):
        for inst in plan.installments.all():
            kind = due_reminder_kind(inst, today)
            if kind is None:
                continue
            r = create_reminder(inst, kind)
            if r is not None:
                created.append(r)
                log(f"{r.get_kind_display()} — الدفعة {inst.ordinal} {plan.year}، عدد الأعضاء المعنيين: {r.recipients}.")
    return created


def maybe_run_reminders():
    """Fallback trigger from page views (at most once a day per process), in addition
    to the scheduled task; the database constraints make concurrent runs harmless."""
    key = f"reminders-run-{timezone.localdate():%Y%m%d}"
    if cache.get(key):
        return
    cache.set(key, True, 60 * 60 * 6)
    try:
        run_reminders()
    except Exception:  # never break a page because of the background check
        import logging
        logging.getLogger(__name__).exception("run_reminders failed")


# ---------------- who sees which reminder ----------------
def hidden_reminder_news_ids(user):
    """Ids of reminder announcements this user must not see.

    A member sees a reminder only while the installment is not fully paid, and only
    the latest reminder of each installment. Accounts not linked to a member see
    none (the bureau follows them on the schedule page)."""
    reminders = list(Reminder.objects.exclude(news=None).select_related("installment__plan")
                     .order_by("installment_id", "-created"))
    if not reminders:
        return set()
    member = getattr(user, "member", None) if user.is_authenticated else None
    hidden, seen_inst, units_cache, index_cache = set(), set(), {}, {}
    for r in reminders:
        inst = r.installment
        if member is None or not member.active or inst.pk in seen_inst:
            hidden.add(r.news_id)
            continue
        seen_inst.add(inst.pk)
        year = inst.plan.year
        if year not in units_cache:
            units_cache[year] = paid_units(member, year)
        if inst.pk not in index_cache:
            index_cache[inst.pk] = installment_index(inst)
        if units_cache[year] >= index_cache[inst.pk]:
            hidden.add(r.news_id)
    return hidden


def attach_my_due(news_items, member):
    """Add `my_due` (amount still owed for that installment) to reminder announcements."""
    if member is None:
        return
    for n in news_items:
        r = getattr(n, "reminder", None) if n.pk else None
        try:
            inst = r.installment if r else None
        except Exception:
            inst = None
        if inst is None:
            continue
        idx = installment_index(inst)
        covered = min(max(paid_units(member, inst.plan.year) - (idx - 1), Decimal(0)), Decimal(1))
        n.my_due = int(round(inst.amount_for(member) * (1 - covered)))
        n.my_deadline = inst.end_date
