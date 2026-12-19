"""Move existing schedules from the old default (pay during the first month of each
installment) to the new one (pay during the whole period: 01/01-30/04, 01/05-31/08,
01/09-31/12). Only installments that still carry the old default dates are changed,
so dates the bureau edited by hand are kept. Payments are never touched.

    python manage.py fix_installment_periods            # show what would change
    python manage.py fix_installment_periods --apply    # change it
"""
import datetime

from django.core.management.base import BaseCommand
from django.db import transaction

from core.models import SubscriptionYear
from core.subscriptions import _add_months, default_installment_dates


def _old_end(start):
    return _add_months(start, 1) - datetime.timedelta(days=1)


class Command(BaseCommand):
    help = "Extend each installment's payment period to its whole period (new default)."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="save the changes")
        parser.add_argument("--year", type=int, help="only this year")

    def handle(self, *args, apply=False, year=None, **opts):
        plans = SubscriptionYear.objects.order_by("year").prefetch_related("installments")
        if year:
            plans = plans.filter(year=year)
        changed = kept = 0
        with transaction.atomic():
            for plan in plans:
                insts = list(plan.installments.order_by("number"))
                for inst in insts:
                    new = default_installment_dates(plan.year, inst.number, len(insts))
                    if inst.start_date != new["start_date"] or inst.end_date != _old_end(inst.start_date):
                        kept += 1
                        continue
                    if inst.end_date == new["end_date"]:
                        continue
                    self.stdout.write(f"{plan.year} الدفعة {inst.number}: "
                                      f"{inst.start_date:%d/%m} → {inst.end_date:%d/%m}  ⇒  "
                                      f"{new['start_date']:%d/%m} → {new['end_date']:%d/%m}")
                    if apply:
                        for k, v in new.items():
                            setattr(inst, k, v)
                        inst.save()
                    changed += 1
            if not apply:
                transaction.set_rollback(True)
        verb = "changed" if apply else "to change (dry run, use --apply)"
        self.stdout.write(f"{changed} installment(s) {verb}; {kept} kept (custom dates).")
