"""Monthly subscription statistics, from the REAL payment dates only.

Two dates are never mixed:
- the due date of an installment: its period in the schedule (Installment.start_date -> end_date;
  due from start_date, late after end_date);
- the payment date: the day the member actually paid (Payment.date). Records without a real
  date (imported from the yearly reports) have date = None: they count in the totals per member
  and per year, but in no month.
"""
import calendar
import datetime
from collections import defaultdict
from decimal import Decimal

from django.db.models import Count, Sum
from django.utils import timezone

from .models import Member, Payment, SubscriptionYear


def month_end(year, month):
    return datetime.date(year, month, calendar.monthrange(year, month)[1])


def months_shown(year, today):
    """Months of `year` that have started (all 12 for a past year)."""
    if year < today.year:
        return 12
    return today.month if year == today.year else 0


def year_stats(year, today=None):
    today = today or timezone.localdate()
    plan = SubscriptionYear.objects.filter(year=year).prefetch_related("installments").first()
    insts = list(plan.installments.all()) if plan else []
    members = list(Member.objects.filter(active=True))

    # payments of subscription year `year`, per member: [(real date or None, units)]
    per_member = defaultdict(list)
    for mid, d, u in Payment.objects.filter(year=year).values_list("member_id", "date", "installments"):
        per_member[mid].append((d, u))

    # revenue: everything actually paid in the calendar month (whatever subscription year it covers)
    by_month = {r["date__month"]: r for r in Payment.objects.filter(date__year=year).values("date__month")
                .annotate(s=Sum("amount"), n=Count("id"), m=Count("member", distinct=True))}

    rows, prev, cum_paid, cum_due = [], None, 0, 0
    for mi in range(1, months_shown(year, today) + 1):
        start, end = datetime.date(year, mi, 1), month_end(year, mi)
        cut = min(end, today)  # the current month is measured up to today
        r = by_month.get(mi, {})
        amount, n_pay, n_payers = r.get("s") or 0, r.get("n") or 0, r.get("m") or 0
        # installments whose deadline has passed at the end of the month
        late_insts = [i for i in insts if i.end_date <= cut]
        need = Decimal(len(late_insts))
        ok = late = unknown = 0
        for m in members:
            known = sum((u for d, u in per_member[m.pk] if d is not None and d <= cut), Decimal(0))
            undated = sum((u for d, u in per_member[m.pk] if d is None), Decimal(0))
            if known >= need:
                ok += 1
            elif known + undated >= need:
                unknown += 1  # depends on payments whose real date is not known
            else:
                late += 1
        # due (schedule) vs received (real dates) for this subscription year, cumulated
        cum_due += sum(i.amount_for(m) for i in insts if start <= i.start_date <= end for m in members)
        cum_paid += sum(int(a) for a in Payment.objects.filter(year=year, date__gte=start, date__lte=end)
                        .values_list("amount", flat=True))
        change = None if prev is None else amount - prev
        pct = round(change * 100 / prev) if prev else None
        rows.append({"month": mi, "start": start, "amount": amount, "n_payments": n_pay, "payers": n_payers,
                     "not_payers": len(members) - n_payers, "ok": ok, "late": late, "unknown": unknown,
                     "deadlines": len(late_insts), "change": change, "pct": pct,
                     "cum_paid": cum_paid, "cum_due": cum_due})
        prev = amount

    undated = Payment.objects.filter(year=year, date__isnull=True).aggregate(n=Count("id"), s=Sum("amount"))
    arrears = sum(m.year_arrears(year) for m in members)
    total = sum(r["amount"] for r in rows)
    best = max(rows, key=lambda r: r["amount"]) if rows and total else None
    return {
        "rows": rows, "n_members": len(members), "total": total,
        "average": round(total / len(rows)) if rows else 0, "best": best,
        "undated_n": undated["n"] or 0, "undated_sum": undated["s"] or 0,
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
