"""Create a login account for every member who has none, with a temporary password.

Usernames are derived from the member's name (core.usernames). Passwords are written only to
MEMBER_ACCOUNTS.md in the project folder (readable by the owner only).
Hand each member their line, then delete the file. Safe to run again:
members who already have an account are skipped.
"""
import os
import secrets
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core.management.base import BaseCommand
from django.db import transaction

from core.models import AccountFlag, Member
from core.roles import MEMBER
from core.usernames import username_for

# no 0/O, 1/l/I: easy to read aloud or copy by hand
ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def temp_password():
    return "".join(secrets.choice(ALPHABET) for _ in range(8))


class Command(BaseCommand):
    help = "Create accounts for members without one (passwords written to MEMBER_ACCOUNTS.md)."

    def handle(self, *args, **opts):
        group = Group.objects.get(name=MEMBER)
        rows = []
        with transaction.atomic():
            for m in Member.objects.filter(user__isnull=True).order_by("id"):
                username = username_for(m.name, lambda u: User.objects.filter(username=u).exists())
                pw = temp_password()
                first, _, last = m.name.strip().partition(" ")
                u = User.objects.create_user(username=username, password=pw,
                                             first_name=first[:150], last_name=last[:150])
                u.groups.add(group)
                AccountFlag.require_change(u)
                m.user = u
                m.save(update_fields=["user"])
                rows.append(f"| {m.id} | {m.name} | {m.phone or '—'} | `{username}` | `{pw}` |")

        if not rows:
            self.stdout.write("Nothing created: every member already has an account.")
            return
        out = Path(settings.BASE_DIR) / "MEMBER_ACCOUNTS.md"
        out.write_text(
            "# حسابات الأعضاء — كلمات مرور مؤقتة\n\n"
            "سلّم كل عضو السطر الخاص به فقط، واطلب منه تغيير كلمة المرور عند تسجيل الدخول لأول مرة "
            "(لوحة التحكم ← تغيير كلمة المرور). **احذف هذا الملف بعد التوزيع.**\n\n"
            "| رقم | الاسم | الهاتف | اسم المستخدم | كلمة المرور المؤقتة |\n"
            "|---|---|---|---|---|\n" + "\n".join(rows) + "\n",
            encoding="utf-8")
        try:
            os.chmod(out, 0o600)
        except OSError:
            pass
        self.stdout.write(self.style.SUCCESS(f"{len(rows)} member accounts created. Passwords in {out.name}"))
