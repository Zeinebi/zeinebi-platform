"""Give a date to the old paid subscriptions and donations that have none (bureau's decision).

Subscriptions: each undated payment is split into one payment per subscription period it covers
(the year has 3 periods of 4 months); each part is dated on the 15th of the first month of its
period (15/01, 15/05, 15/09). The original record keeps its receipt number for its first part;
the other parts are new payments with their own receipts. Each member's total per year is unchanged.
Donations: the undated donations of each year are spread in order over 15/01, 15/05 and 15/09.
Dates already recorded are never changed; cancelled payments are left as they are.
Chosen dates are marked (date_assigned) so they can always be told apart in the database.

    python manage.py assign_dates            # show what would change
    python manage.py assign_dates --apply    # change it
"""
from collections import defaultdict
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Sum

from core.models import AuditLog, Donation, Payment, PaymentAllocation
from core.subscriptions import period_months, rebuild_all_allocations

DAY = 15


def _totals():
    return {(m, y): (a, u) for m, y, a, u in Payment.objects.values_list("member_id", "year")
            .annotate(a=Sum("amount"), u=Sum("installments")).values_list("member_id", "year", "a", "u")}


def plan_payments():
    """[(payment, [(period, units, amount, date)])] from the current period split, before any change."""
    rebuild_all_allocations()
    out = []
    for p in Payment.objects.filter(date__isnull=True).order_by("id"):
        parts = [(a.period, a.units, a.amount, a.month.replace(day=DAY))
                 for a in PaymentAllocation.objects.filter(payment=p).order_by("period")]
        if parts:
            out.append((p, parts))
    return out


def plan_donations():
    out = []
    by_year = defaultdict(list)
    for d in Donation.objects.filter(date__isnull=True).order_by("id"):
        by_year[d.year].append(d)
    for year, items in by_year.items():
        months = [m for _, m in period_months(year)]
        for i, d in enumerate(items):
            out.append((d, months[i % len(months)].replace(day=DAY)))
    return out


class Command(BaseCommand):
    help = "Date the old undated paid subscriptions (split per period) and donations: 15/01, 15/05, 15/09."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="save the changes")

    def handle(self, *args, apply=False, **opts):
        pays, dons = plan_payments(), plan_donations()
        n_new = sum(len(parts) - 1 for _, parts in pays)
        by_date = defaultdict(lambda: [0, 0])
        for _, parts in pays:
            for _, _, amount, d in parts:
                by_date[d][0] += 1
                by_date[d][1] += amount
        self.stdout.write(f"payments to date: {len(pays)} (+{n_new} new parts); donations to date: {len(dons)}")
        for d in sorted(by_date):
            self.stdout.write(f"  {d:%d/%m/%Y}: {by_date[d][0]} parts, {by_date[d][1]}")
        don_dates = defaultdict(int)
        for _, d in dons:
            don_dates[d] += 1
        self.stdout.write("  donations: " + ", ".join(f"{d:%d/%m/%Y}={n}" for d, n in sorted(don_dates.items())))
        if not apply:
            self.stdout.write("Nothing changed (use --apply).")
            return

        before = _totals()
        don_before = dict(Donation.objects.values_list("year").annotate(s=Sum("amount")))
        with transaction.atomic():
            for p, parts in pays:
                (_, u0, a0, d0), rest = parts[0], parts[1:]
                for _, u, a, d in rest:
                    Payment.objects.create(member=p.member, year=p.year, installments=u, amount=a, date=d,
                                           note=(p.note + " — جزء من دفعة مقسمة حسب الفترة")[:200],
                                           recorded_by=p.recorded_by, date_assigned=True)
                p.installments, p.amount, p.date, p.date_assigned = u0, a0, d0, True
                p.save()
            for d, day in dons:
                d.date, d.date_assigned = day, True
                d.save(update_fields=["date", "date_assigned"])
            after = _totals()
            don_after = dict(Donation.objects.values_list("year").annotate(s=Sum("amount")))
            if after != before or don_after != don_before:
                raise CommandError("totals changed: nothing saved")
            if Payment.objects.filter(date__isnull=True).exists() and pays:
                left = Payment.objects.filter(date__isnull=True).count()
                self.stdout.write(f"warning: {left} undated payments without a period split were left as they are")
            AuditLog.log(None, "تأريخ السجلات القديمة",
                         "اشتراكات وتبرعات",
                         f"عدد الدفعات: {len(pays)} (الأجزاء الجديدة: {n_new})، وعدد التبرعات: {len(dons)}، في 15/01 و15/05 و15/09")
        self.stdout.write(self.style.SUCCESS(f"Done. Totals per member and per year unchanged "
                                             f"({sum(a for a, _ in after.values())})."))
