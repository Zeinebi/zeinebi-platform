"""2025 accounts from the office's annual report 2025: ledger lines and donors.

Used by `manage.py seed` and, once, by `manage.py load_report_2025` on a database
that only had 2026. Data comes from core.seed_data (private.py, else sample.py).
"""
import datetime

from django.db import transaction

from .models import Donation, LedgerEntry, Member

DATE = datetime.date(2025, 12, 31)


def _norm(name):
    s = name.strip()
    for a, b in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ة", "ه"), ("ى", "ي")):
        s = s.replace(a, b)
    return s.replace(" ", "")


def is_carryover(label):
    label = label.strip()
    return label.startswith("رصيد") and ("باق" in label or "سابق" in label) or label.startswith("متبقي")


@transaction.atomic
def load(force=False):
    """Create the 2025 ledger and donors unless 2025 already has some. Returns counts."""
    from .seed_data import DONORS_2025, EXPENSE_2025, INCOME_2025
    done = {"ledger": 0, "donations": 0}
    if force or not LedgerEntry.objects.filter(date__year=2025).exists():
        for label, amount in INCOME_2025:
            LedgerEntry.objects.create(kind=LedgerEntry.INCOME, label=label, amount=amount, date=DATE,
                                       carryover=is_carryover(label), note="من التقرير السنوي 2025")
        for label, amount in EXPENSE_2025:
            LedgerEntry.objects.create(kind=LedgerEntry.EXPENSE, label=label, amount=amount, date=DATE,
                                       note="من التقرير السنوي 2025")
        done["ledger"] = len(INCOME_2025) + len(EXPENSE_2025)
    if force or not Donation.objects.filter(date__year=2025).exists():
        members = {_norm(m.name): m for m in Member.objects.all()}
        for name, amount in DONORS_2025:
            Donation.objects.create(donor_name=name, member=members.get(_norm(name)), amount=amount, date=DATE,
                                    campaign="نشاطات المكتب الموسمية 2025")
        done["donations"] = len(DONORS_2025)
    return done
