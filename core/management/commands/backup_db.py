from django.core.management.base import BaseCommand

from core.backup import backup_db


class Command(BaseCommand):
    help = "Copy the database into backups/ now (the daily job does it once a week)."

    def handle(self, *args, **opts):
        path = backup_db(force=True)
        self.stdout.write(self.style.SUCCESS(f"Backup: {path}"))
