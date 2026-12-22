"""Load the data of the 2025–2026 report and create the roles and test accounts.

    python manage.py seed            # first time
    python manage.py seed --reset    # wipe platform data and reload
"""
import datetime as dt
import secrets
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import Group, Permission, User
from django.core.management.base import BaseCommand
from django.db import transaction

from core import roles
from core import report_2025
from core.models import Achievement, Donation, LedgerEntry, Member, Message, News, Payment

D = dt.date

# ---- report data: core/seed_data/private.py if present, else sample data ------
from core.seed_data import (DONORS_2026, EXPENSE, FULL_2025, INCOME, SUBS_2026,  # noqa: E402
                            TEST_MEMBER, UNPAID_2025)
ACHIEVEMENTS = [
    ("2025", "تنظيم حفل التكريم السنوي للمتفوقين في المسابقات الوطنية – نسخة 2025.", "Cérémonie annuelle d'honneur des lauréats des examens nationaux – édition 2025."),
    ("2026", "تنظيم حفل التكريم السنوي للمتفوقين في المسابقات الوطنية – نسخة 2026.", "Cérémonie annuelle d'honneur des lauréats des examens nationaux – édition 2026."),
    ("both", "تنظيم السقاية للمسابقات الوطنية ببلدية الغائرة لسنتي 2025 و2026.", "Ravitaillement des examens nationaux à El Ghaira (2025 et 2026)."),
    ("2025", "حفل تكريم مشترك مع النادي الثقافي والرياضي لشباب قرية نودر في وادي نودر – النسخة الأولى.", "Cérémonie conjointe avec le club de Noudar – 1re édition."),
    ("2026", "حفل تكريم مشترك مع النادي الثقافي والرياضي لشباب قرية نودر في وادي نودر – النسخة الثانية.", "Cérémonie conjointe avec le club de Noudar – 2e édition."),
    ("both", "تنفيذ الأعمال الخيرية للمنظمة: توزيعات مالية وسلال غذائية وماكينات خياطة وأضاحي بانواكشوط والغائرة ونودر.", "Actions caritatives à Nouakchott, El Ghaira et Noudar."),
    ("2025", "تنظيم الأعمال الميدانية للقافلة الصحية متعددة التخصصات ببلدية الغائرة.", "Caravane médicale pluridisciplinaire à El Ghaira."),
    ("2026", "تنظيم الأعمال الميدانية للقافلة الصحية لطب وجراحة العيون ببلدية الغائرة.", "Caravane d'ophtalmologie à El Ghaira."),
    ("2025", "المشاركة في اجتماع أنودر لسنة 2025.", "Participation à la réunion d'Anoudar 2025."),
    ("both", "المشاركة في تمثيل المجتمع في مهرجان أهل الشيخ أمني في شكار كادل.", "Festival Ehl Cheikh Emni à Chkar Kadel."),
    ("both", "المشاركة في المؤتمر الدولي للسيرة النبوية (التجمع الثقافي الإسلامي) لسنتي 2025 و2026.", "Congrès international de la Sîra 2025 et 2026."),
    ("both", "تحصيل موارد مالية ثابتة عبر الاشتراكات الشهرية وحملات التبرع ومساهمات المجلس.", "Ressources stables : cotisations, dons et contributions du Conseil."),
]

TEST_ACCOUNTS = [
    # username, role, linked member name, staff?
    ("admin", roles.ADMIN, None, True),
    ("finance", roles.FINANCE, None, True),
    ("media", roles.MEDIA, None, True),
    ("member", roles.MEMBER, TEST_MEMBER, False),
]


def norm(name):
    """Loose key to merge the same person spelled differently across report tables."""
    s = name.strip()
    for a, b in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ة", "ه"), ("ى", "ي")):
        s = s.replace(a, b)
    return s.replace(" ", "")


class Command(BaseCommand):
    help = "Load the report data, the roles and the test accounts."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="delete platform data first")
        parser.add_argument("--no-file", action="store_true", help="don't write TEST_ACCOUNTS.md (tests)")
        parser.add_argument("--no-test-accounts", action="store_true",
                            help="production: load the report data and roles, but create no test accounts")

    @transaction.atomic
    def handle(self, *args, reset=False, no_file=False, no_test_accounts=False, **opts):
        if reset:
            for m in (Payment, Donation, LedgerEntry, Achievement, News, Message, Member):
                m.objects.all().delete()
            User.objects.filter(username__in=[a[0] for a in TEST_ACCOUNTS]).delete()
        elif Member.objects.exists():
            self.stdout.write("Data already loaded (use --reset to reload).")
            return

        groups = self.make_groups()

        members = {}

        def member(name, cat):
            k = norm(name)
            if k not in members:
                members[k] = Member.objects.create(name=name, category=cat, joined=D(2025, 1, 25))
            return members[k]

        for name, cat in FULL_2025:
            Payment.objects.create(member=member(name, cat), year=2025, installments=3, date=None,  # the report has no dates
                                   note="من تقرير 2025")
        for name, cat in UNPAID_2025:
            member(name, cat)
        for name, cat, n in SUBS_2026:
            m = member(name, cat)
            m.category = cat
            m.save()
            Payment.objects.create(member=m, year=2026, installments=n, date=None,
                                   note="الدفعة الأولى والثانية 2026 — من التقرير")
        for name, amount in DONORS_2026:
            Donation.objects.create(donor_name=name, member=members.get(norm(name)), amount=amount,
                                    year=2026, date=None)  # the report has no dates
        for label, amount in INCOME:
            LedgerEntry.objects.create(kind=LedgerEntry.INCOME, label=label, amount=amount, year=2026, date=None,
                                       carryover=report_2025.is_carryover(label))
        for label, amount in EXPENSE:
            LedgerEntry.objects.create(kind=LedgerEntry.EXPENSE, label=label, amount=amount, year=2026, date=None)
        report_2025.load()
        for i, (y, ar, fr) in enumerate(ACHIEVEMENTS):
            Achievement.objects.create(year=y, text=ar, text_fr=fr, order=i)
        News.objects.create(title="إطلاق منصة مكتب شباب منظمة بلات للتكافل الاجتماعي والتنمية",
                            body="يسر مكتب الشباب أن يعلن إطلاق منصته الرقمية لمتابعة الأنشطة والاشتراكات، وتعزيز الشفافية المالية.")
        News.objects.create(title="تذكير بالاشتراكات", is_public=False,
                            body="نذكّر الأعضاء بسداد الدفعة الثالثة من اشتراكات 2026 قبل نهاية السنة.")

        lines = [] if no_test_accounts else self.make_accounts(groups, members)
        self.stdout.write(self.style.SUCCESS(
            f"Loaded {Member.objects.count()} members, {Payment.objects.count()} payments, "
            f"{Donation.objects.count()} donations."))
        if no_file or no_test_accounts:
            return
        out = Path(settings.BASE_DIR) / "TEST_ACCOUNTS.md"
        out.write_text(
            "# حسابات التجربة (للتطوير فقط)\n\n"
            "أنشئت بأمر `python manage.py seed`. غيّر كلمات المرور أو احذف الحسابات قبل النشر.\n\n"
            "| المستخدم | الدور | كلمة المرور |\n|---|---|---|\n" + "\n".join(lines) + "\n",
            encoding="utf-8")
        self.stdout.write(f"Test accounts written to {out.name}")

    def make_groups(self):
        groups = {}
        for name in [roles.MEMBER, *roles.STAFF_GROUPS]:
            g, _ = Group.objects.get_or_create(name=name)
            g.permissions.clear()
            for model, actions in roles.GROUP_PERMISSIONS.get(name, {}).items():
                for a in actions:
                    g.permissions.add(Permission.objects.get(codename=f"{a}_{model}"))
            groups[name] = g
        return groups

    def make_accounts(self, groups, members):
        lines = []
        for username, role, member_name, staff in TEST_ACCOUNTS:
            pw = secrets.token_urlsafe(9)
            u = User.objects.create_user(username=username, password=pw, is_staff=staff)
            u.groups.add(groups[role])
            if member_name:
                m = members[norm(member_name)]
                m.user = u
                m.save()
                u.first_name = m.name
                u.save()
            lines.append(f"| `{username}` | {role} | `{pw}` |")
        return lines
