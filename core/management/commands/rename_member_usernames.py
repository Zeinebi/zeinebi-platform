"""Replace the m<id> usernames with names derived from each member's name.

Passwords do not change. Without --apply it only prints the proposed names.
With --apply it renames the accounts, updates MEMBER_ACCOUNTS.md and
rebuilds MEMBER_ACCOUNTS.pdf if those files exist.
"""
import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import transaction

from core.models import Member
from core.usernames import username_for


class Command(BaseCommand):
    help = "Rename m<id> member accounts to usernames derived from the member's name."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, apply=False, **opts):
        members = (Member.objects.filter(user__username__regex=r"^m[0-9]+$")
                   .select_related("user").order_by("id"))
        existing = set(User.objects.values_list("username", flat=True))
        plan = []
        for m in members:
            new = username_for(m.name, existing)
            existing.add(new)
            plan.append((m, m.user.username, new))
            self.stdout.write(f"{m.id:>4}  {m.user.username:<6} -> {new:<22} {m.name}")
        if not plan:
            self.stdout.write("Nothing to rename.")
            return
        if not apply:
            self.stdout.write(f"{len(plan)} to rename. Run again with --apply to do it.")
            return

        with transaction.atomic():
            for m, old, new in plan:
                User.objects.filter(pk=m.user_id).update(username=new)

        md = Path(settings.BASE_DIR) / "MEMBER_ACCOUNTS.md"
        if md.exists():
            text = md.read_text(encoding="utf-8")
            for _, old, new in plan:
                text = re.sub(rf"`{re.escape(old)}`", f"`{new}`", text)
            md.write_text(text, encoding="utf-8")
            call_command("accounts_pdf", stdout=self.stdout)
        self.stdout.write(self.style.SUCCESS(f"{len(plan)} usernames renamed."))
