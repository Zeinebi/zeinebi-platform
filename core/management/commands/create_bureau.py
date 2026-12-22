"""Create login accounts for the bureau, with temporary passwords.

Passwords are written only to BUREAU_ACCOUNTS.md in the project folder.
Download that file, hand each person their line, then delete it.
"""
import secrets
import string
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core.management.base import BaseCommand

from core.models import AccountFlag, Member
from core.roles import MEMBER

from core.seed_data import BUREAU  # noqa: E402  (private.py if present, else sample)


def norm(name):
    s = name.strip()
    for a, b in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ة", "ه"), ("ى", "ي")):
        s = s.replace(a, b)
    return s.replace(" ", "")


def temp_password():
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(10))


class Command(BaseCommand):
    help = "Create the bureau's accounts with temporary passwords (written to BUREAU_ACCOUNTS.md)."

    def handle(self, *args, **opts):
        members = {norm(m.name): m for m in Member.objects.all()}
        rows = []
        for username, name, post, role, staff in BUREAU:
            if User.objects.filter(username=username).exists():
                self.stdout.write(f"{username}: already exists, skipped")
                continue
            pw = temp_password()
            first, _, last = name.partition(" ")
            u = User.objects.create_user(username=username, password=pw, first_name=first,
                                         last_name=last, is_staff=staff)
            u.groups.add(Group.objects.get(name=role))
            AccountFlag.require_change(u)
            if role != MEMBER:
                u.groups.add(Group.objects.get(name=MEMBER))
            m = members.get(norm(name))
            linked = ""
            if m and m.user_id is None:
                m.user = u
                m.save(update_fields=["user"])
                linked = m.name
            rows.append(f"| {name} | {post} | {role} | `{username}` | `{pw}` | {linked or '—'} |")
            self.stdout.write(f"{username}: created ({role})")

        if not rows:
            self.stdout.write("Nothing created.")
            return
        out = Path(settings.BASE_DIR) / "BUREAU_ACCOUNTS.md"
        out.write_text(
            "# حسابات المكتب — كلمات مرور مؤقتة\n\n"
            "سلّم كل شخص السطر الخاص به فقط، واطلب منه تغيير كلمة المرور عند تسجيل الدخول لأول مرة "
            "(لوحة التحكم ← تغيير كلمة المرور). **احذف هذا الملف بعد التوزيع.**\n\n"
            "| الاسم | المنصب | الدور | اسم المستخدم | كلمة المرور المؤقتة | العضو المرتبط |\n"
            "|---|---|---|---|---|---|\n" + "\n".join(rows) + "\n",
            encoding="utf-8")
        self.stdout.write(self.style.SUCCESS(f"{len(rows)} accounts created. Passwords in {out}"))
