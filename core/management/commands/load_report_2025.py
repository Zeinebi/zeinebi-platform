"""Add the 2025 accounts (ledger lines + donors of the annual report 2025).
Does nothing for a part that 2025 already has, so it is safe to run twice."""
from django.core.management.base import BaseCommand

from core import report_2025


class Command(BaseCommand):
    help = "Load the 2025 ledger and donors from the annual report 2025."

    def handle(self, *args, **opts):
        done = report_2025.load()
        self.stdout.write(f"2025: {done['ledger']} ledger line(s), {done['donations']} donation(s) added. OK")
