"""Daily job (PythonAnywhere scheduled task):

    cd ~/platform && python3.12 manage.py send_reminders

Creates the schedule of the current year if missing (and next year's in December),
then publishes the subscription reminders that are due, each at most once.
"""
from django.core.management.base import BaseCommand

from core.backup import backup_db
from core.subscriptions import run_reminders


class Command(BaseCommand):
    help = "Create due subscription reminders (idempotent; run daily)."

    def handle(self, *args, **opts):
        created = run_reminders(log=lambda m: self.stdout.write(m))
        self.stdout.write(self.style.SUCCESS(f"OK — {len(created)} reminder(s) created."))
        path = backup_db()
        if path:
            self.stdout.write(f"Weekly backup: {path.name}")
