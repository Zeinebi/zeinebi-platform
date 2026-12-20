"""Monthly subscription statistics.

Two dates are never mixed:
- the due date of an installment: its period in the schedule (Installment.start_date -> end_date;
  due from start_date, late after end_date);
- the payment date: the day the member actually paid (Payment.date).

Payments without a real date (imported from the yearly reports) are counted in the first month
of the subscription period they cover, as ESTIMATED amounts (PaymentAllocation), always shown
apart from the real ones. A payment that was not made is never counted.
"""
import calendar
import datetime
from collections import defaultdict
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from .models import Member, Payment, PaymentAllocation, SubscriptionYear


def month_end(year, month):
    return datetime.date(year, month, calendar.monthrange(year, month)[1])


def months_shown(year, today):
    """Months of `year` that have started (all 12 for a past year)."""
    if year < today.year:
        return 12
    return today.month if year == today.year else 0


def money_by_month(year):
    """{month: (real, estimated)} of everything paid in calendar `year`, whatever subscription
    year it covers: real = by real payment date, estimated = undated payments' estimated months."""
    out = defaultdict(lambda: [0, 0])
    for d, a in Payment.objects.filter(date__year=year).values_list("date", "amount"):
        out[d.month][0] += a
    for m, a in PaymentAllocation.objects.filter(month__year=year, payment__cancelled=False).values_list("month", "amount"):
        out[m.month][1] += a
    return out


def year_stats(year, today=None):
    today = today or timezone.localdate()
    plan = SubscriptionYear.objects.filter(year=year).prefetch_related("installments").first()
    insts = list(plan.installments.all()) if plan else []
    members = list(Member.objects.filter(active=True))
    member_ids = {m.pk for m in members}

    # coverage of subscription year `year` per member: [(day it counts from, units, estimated?)]
    cover = defaultdict(list)
    undated_left = defaultdict(Decimal)  # undated payments with no estimate (should not happen)
    estimated_ids = set()
    for a in PaymentAllocation.objects.filter(year=year, payment__cancelled=False).select_related("payment"):
        cover[a.payment.member_id].append((a.month, a.units, True))
        estimated_ids.add(a.payment_id)
    for p in Payment.objects.filter(year=year):
        if p.date is not None:
            cover[p.member_id].append((p.date, p.installments, False))
        elif p.pk not in estimated_ids:
            undated_left[p.member_id] += p.installments

    money = money_by_month(year)
    payers = defaultdict(lambda: [set(), set()])  # month -> (real payers, estimated payers)
    for mid, d in Payment.objects.filter(date__year=year).values_list("member_id", "date"):
        payers[d.month][0].add(mid)
    for mid, m in (PaymentAllocation.objects.filter(month__year=year, payment__cancelled=False)
                   .values_list("payment__member_id", "month")):
        payers[m.month][1].add(mid)
    n_real_pay = defaultdict(int)
    for d in Payment.objects.filter(date__year=year).values_list("date", flat=True):
        n_real_pay[d.month] += 1

    rows, prev, cum_real, cum_est, cum_due = [], None, 0, 0, 0
    year_real = defaultdict(int)  # real money of subscription year `year`, by month
    for d, a in Payment.objects.filter(year=year, date__isnull=False).values_list("date", "amount"):
        if d.year == year:
            year_real[d.month] += a
    year_est = defaultdict(int)
    for m, a in PaymentAllocation.objects.filter(year=year, payment__cancelled=False).values_list("month", "amount"):
        if m.year == year:
            year_est[m.month] += a
    for mi in range(1, months_shown(year, today) + 1):
        start, end = datetime.date(year, mi, 1), month_end(year, mi)
        cut = min(end, today)  # the current month is measured up to today
        real, est = money[mi]
        late_insts = [i for i in insts if i.end_date <= cut]
        need = Decimal(len(late_insts))
        ok = ok_est = late = unknown = 0
        for m in members:
            got = [(u, e) for d, u, e in cover[m.pk] if d <= cut]
            real_u = sum((u for u, e in got if not e), Decimal(0))
            all_u = sum((u for u, e in got), Decimal(0))
            if real_u >= need:
                ok += 1
            elif all_u >= need:
                ok_est += 1  # on time only according to the estimated months
            elif all_u + undated_left[m.pk] >= need:
                unknown += 1
            else:
                late += 1
        cum_due += sum(i.amount_for(m) for i in insts if start <= i.start_date <= end for m in members)
        cum_real += year_real[mi]
        cum_est += year_est[mi]
        amount = real + est
        change = None if prev is None else amount - prev
        pct = round(change * 100 / prev) if prev else None
        pr, pe = payers[mi]
        all_payers = (pr | pe) & member_ids
        rows.append({"month": mi, "start": start, "amount": amount, "real": real, "estimated": est,
                     "n_payments": n_real_pay[mi], "payers": len(all_payers),
                     "payers_est": len((pe - pr) & member_ids), "not_payers": len(members) - len(all_payers),
                     "ok": ok, "ok_est": ok_est, "late": late, "unknown": unknown, "deadlines": len(late_insts),
                     "change": change, "pct": pct, "cum_real": cum_real, "cum_paid": cum_real + cum_est,
                     "cum_due": cum_due})
        prev = amount

    undated = Payment.objects.filter(year=year, date__isnull=True)
    est_total = PaymentAllocation.objects.filter(year=year, payment__cancelled=False).aggregate(s=Sum("amount"))["s"] or 0
    arrears = sum(m.year_arrears(year) for m in members)
    total = sum(r["amount"] for r in rows)
    best = max(rows, key=lambda r: r["amount"]) if rows and total else None
    return {
        "rows": rows, "n_members": len(members), "total": total,
        "total_real": sum(r["real"] for r in rows), "total_est": sum(r["estimated"] for r in rows),
        "average": round(total / len(rows)) if rows else 0, "best": best,
        "undated_n": undated.count(), "undated_sum": undated.aggregate(s=Sum("amount"))["s"] or 0,
        "estimated_sum": est_total,
        "arrears": arrears, "n_late_now": sum(1 for m in members if m.year_arrears(year) > 0),
        "has_plan": plan is not None,
    }


def years_available(today=None):
    today = today or timezone.localdate()
    ys = {d.year for d in Payment.objects.dates("date", "year")}
    ys |= set(SubscriptionYear.objects.filter(year__lte=today.year).values_list("year", flat=True))
    ys |= set(Payment.objects.values_list("year", flat=True))
    ys.add(today.year)
    return sorted((y for y in ys if y <= today.year), reverse=True)
