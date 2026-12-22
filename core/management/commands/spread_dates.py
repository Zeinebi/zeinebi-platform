"""Spread the CHOSEN dates (date_assigned, old records that had no date) over the 12 months.

Subscriptions: each payment stays in its own subscription period (3 periods of 4 months:
January-April, May-August, September-December); the payments of a period are spread in turn over
its 4 months, on the 15th. Donations and expenses: spread in turn over the 12 months of their year,
on the 15th (expenses that had no date get one, marked as chosen).
Only dates chosen by assign_dates are moved: dates recorded for real are never touched, and no
amount changes. A date is never put after today.

    python manage.py spread_dates            # show what would change
    python manage.py spread_dates --apply    # change it
"""
import datetime
from collections import defaultdict

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from core.models import INSTALLMENTS_PER_YEAR, AuditLog, Donation, LedgerEntry, Payment, SubscriptionYear
from core.subscriptions import default_installment_dates

DAY = 15


def periods(year):
    """[[first day of each month]] of each subscription period of `year`."""
    plan = SubscriptionYear.objects.filter(year=year).first()
    insts = list(plan.installments.order_by("number")) if plan else []
    spans = ([(i.start_date, i.end_date) for i in insts] if insts else
             [(d["start_date"], d["end_date"]) for d in
              (default_installment_dates(year, k, INSTALLMENTS_PER_YEAR) for k in range(1, INSTALLMENTS_PER_YEAR + 1))])
    out = []
    for start, end in spans:
        months, d = [], start.replace(day=1)
        while d <= end:
            months.append(d)
            d = (d + datetime.timedelta(days=32)).replace(day=1)
        out.append(months)
    return out


def _cap(d, today):
    return min(d, today)


def plan_changes(today):
    """[(obj, new date)] for the chosen dates, payments then donations."""
    changes = []
    groups = defaultdict(list)  # (year, period index) -> payments
    for p in Payment.all_objects.filter(date_assigned=True).order_by("id"):
        ps = periods(p.year)
        idx = next((i for i, months in enumerate(ps)
                    if any((m.year, m.month) == (p.date.year, p.date.month) for m in months)), None)
        if idx is None:
            continue
        groups[(p.year, idx)].append(p)
    for (year, idx), items in sorted(groups.items()):
        months = periods(year)[idx]
        for i, p in enumerate(items):
            changes.append((p, _cap(months[i % len(months)].replace(day=DAY), today)))
    by_year = defaultdict(list)
    for d in Donation.objects.filter(date_assigned=True).order_by("id"):
        by_year[d.year].append(d)
    for year, items in sorted(by_year.items()):
        for i, d in enumerate(items):
            changes.append((d, _cap(datetime.date(year, 1 + i % 12, DAY), today)))
    from django.db.models import Q
    by_year = defaultdict(list)
    for e in (LedgerEntry.objects.filter(kind=LedgerEntry.EXPENSE)
              .filter(Q(date__isnull=True) | Q(date_assigned=True)).order_by("id")):
        by_year[e.year].append(e)
    for year, items in sorted(by_year.items()):
        for i, e in enumerate(items):
            changes.append((e, _cap(datetime.date(year, 1 + i % 12, DAY), today)))
    return changes


class Command(BaseCommand):
    help = "Spread the chosen dates of old records over all the months (within each 4-month period)."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="save the changes")

    def handle(self, *args, apply=False, **opts):
        today = timezone.localdate()
        changes = plan_changes(today)
        count = defaultdict(lambda: defaultdict(int))
        for o, d in changes:
            count[type(o).__name__][d] += 1
        for kind, dates in count.items():
            self.stdout.write(f"{kind}: " + ", ".join(f"{d:%m/%Y}={n}" for d, n in sorted(dates.items())))
        if not apply:
            self.stdout.write("Nothing changed (use --apply).")
            return
        totals = lambda: (Payment.objects.aggregate(s=Sum("amount"))["s"], Donation.objects.aggregate(s=Sum("amount"))["s"],
                          sorted(LedgerEntry.objects.values_list("year", "kind").annotate(s=Sum("amount"))))
        before = totals()
        real_before = list(Payment.all_objects.filter(date_assigned=False).values_list("id", "date").order_by("id"))
        with transaction.atomic():
            for o, d in changes:
                if o.date != d or not o.date_assigned:
                    o.date, o.date_assigned = d, True
                    o.save(update_fields=["date", "date_assigned"])
            real_after = list(Payment.all_objects.filter(date_assigned=False).values_list("id", "date").order_by("id"))
            if totals() != before or real_after != real_before:
                raise CommandError("totals or recorded dates changed: nothing saved")
            AuditLog.log(None, "توزيع التواريخ المختارة على الأشهر", "اشتراكات وتبرعات",
                         f"عدد السجلات: {len(changes)}. كل دفعة داخل فترتها (4 أشهر)، والتبرعات والنفقات على 12 شهراً، في اليوم 15")
        self.stdout.write(self.style.SUCCESS(f"Done: {len(changes)} chosen dates spread; totals unchanged."))
