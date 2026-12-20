"""Recompute the estimated months of the payments that have no real date.

    python manage.py rebuild_estimates
"""
from django.core.management.base import BaseCommand

from core.models import Payment, PaymentAllocation
from core.subscriptions import rebuild_all_allocations


class Command(BaseCommand):
    help = "Spread undated payments over the first month of the periods they cover (estimated)."

    def handle(self, *args, **opts):
        n = rebuild_all_allocations()
        undated = Payment.objects.filter(date__isnull=True)
        missing = undated.exclude(pk__in=PaymentAllocation.objects.values("payment")).count()
        self.stdout.write(f"estimated shares: {n} for {undated.count()} undated payments; without estimate: {missing}")
