import io

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from .models import Donation, Member, Payment
from .seed_data import TEST_MEMBER


class RoleAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed", "--reset", "--no-file", stdout=io.StringIO())

    def login(self, username):
        self.client.force_login(User.objects.get(username=username))

    def status(self, name, *args):
        return self.client.get(reverse(name, args=args)).status_code

    def test_visitor(self):
        for name in ("home", "about", "achievements", "news", "login"):
            self.assertEqual(self.status(name), 200, name)
        for name in ("finance", "dashboard", "my_space", "finance_admin", "inbox", "stats"):
            self.assertEqual(self.status(name), 302, name)  # sent to login

    def test_visitor_sees_no_member_names_or_internal_news(self):
        html = self.client.get(reverse("home")).content.decode()
        self.assertNotIn("344 730", html)  # no balance for visitors
        self.assertNotIn(reverse("finance"), html)  # no link to the finance page
        self.assertNotIn("تذكير بالاشتراكات", self.client.get(reverse("news")).content.decode())

    def test_member(self):
        self.login("member")
        self.assertEqual(self.status("my_space"), 200)
        html = self.client.get(reverse("my_space")).content.decode()
        self.assertIn(TEST_MEMBER, html)
        self.assertIn("تذكير بالاشتراكات", html)  # internal news
        for name in ("finance_admin", "inbox", "stats"):
            self.assertEqual(self.status(name), 403, name)
        self.assertEqual(self.status("export_csv", "subscriptions"), 403)
        self.assertNotEqual(self.client.get("/admin/").status_code, 200)
        # news and achievements tiles: read-only pages, no management links
        dash = self.client.get(reverse("dashboard")).content.decode()
        self.assertIn(f'href="{reverse("news")}"', dash)
        self.assertIn(f'href="{reverse("achievements")}"', dash)
        self.assertNotIn(reverse("manage", args=["news"]), dash)
        self.assertEqual(self.status("manage", "news"), 403)
        self.assertEqual(self.status("manage", "achievements"), 403)

    def test_media_dashboard_keeps_edit_tiles(self):
        self.login("media")
        dash = self.client.get(reverse("dashboard")).content.decode()
        self.assertIn(reverse("manage", args=["news"]), dash)
        self.assertIn(reverse("manage", args=["achievements"]), dash)

    def test_finance(self):
        self.login("finance")
        self.assertEqual(self.status("finance_admin"), 200)
        self.assertEqual(self.status("export_csv", "subscriptions"), 200)
        self.assertEqual(self.status("manage", "payments"), 200)
        self.assertEqual(self.status("manage", "news"), 403)
        self.assertEqual(self.status("accounts_admin"), 403)
        self.assertEqual(self.status("stats"), 403)

    def test_finance_records_payment(self):
        self.login("finance")
        m = Member.objects.get(name=TEST_MEMBER)
        before = m.year_paid(2026)
        r = self.client.post(reverse("finance_admin"), {"member": m.pk, "year": 2026, "installments": 1,
                                                        "amount": "", "date": "2026-12-01", "note": ""})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(m.year_paid(2026), before + 2000)  # category 500 -> 4 months = 2000
        self.assertEqual(Payment.objects.latest("id").recorded_by.username, "finance")

    def test_media(self):
        self.login("media")
        self.assertEqual(self.status("manage", "news"), 200)
        self.assertEqual(self.status("manage", "payments"), 403)
        self.assertEqual(self.status("finance_admin"), 403)
        self.assertEqual(self.status("inbox"), 200)

    def test_admin(self):
        self.login("admin")
        for name in ("finance_admin", "inbox", "stats", "dashboard"):
            self.assertEqual(self.status(name), 200, name)
        for name, args in (("accounts_admin", ()), ("members_admin", ()), ("manage", ("news",)), ("manage", ("payments",))):
            self.assertEqual(self.status(name, *args), 200, name)

    def test_admin_views_money_but_cannot_modify(self):
        self.login("admin")
        for res in ("payments", "donations", "ledger"):
            self.assertEqual(self.status("manage", res), 200, res)
        p = Payment.objects.first()
        r = self.client.post(reverse("manage", args=["payments"]), {"id": p.pk, "member": p.member_id, "year": p.year,
                             "installments": 3, "amount": 1, "date": "2026-01-01", "note": ""})
        self.assertEqual(r.status_code, 403)
        p.refresh_from_db()
        self.assertNotEqual(p.amount, 1)
        html = self.client.get(reverse("finance_admin")).content.decode()
        self.assertNotIn('name="installments"', html)  # no payment form
        m = Member.objects.first()
        r = self.client.post(reverse("finance_admin"), {"member": m.pk, "year": 2026, "installments": 1,
                                                        "amount": "", "date": "2026-12-01", "note": ""})
        self.assertEqual(r.status_code, 403)

    def test_report_totals(self):
        from .seed_data import EXPENSE, INCOME, SUBS_2026
        sp = lambda n: f"{n:,}".replace(",", " ")
        self.assertEqual(sum(p.amount for p in Payment.objects.filter(year=2026)),
                         sum(cat * 4 * n for _, cat, n in SUBS_2026))
        self.login("member")
        html = self.client.get(reverse("finance"), {"y": 2026}).content.decode()
        income, expense = sum(a for _, a in INCOME), sum(a for _, a in EXPENSE)
        for total in (sp(income), sp(expense), sp(income - expense)):
            self.assertIn(total, html)

    def test_achievements_newest_year_first(self):
        years = [a.year for a in self.client.get(reverse("achievements")).context["items"]]
        keys = ["2026" if y == "both" else y for y in years]
        self.assertEqual(keys, sorted(keys, reverse=True))

    def test_achievement_categories_icons_and_links(self):
        from .models import Achievement, guess_achievement_category as g
        self.assertEqual(g("تنظيم حفل التكريم السنوي للمتفوقين في المسابقات الوطنية"), "education")
        self.assertEqual(g("تنظيم السقاية للمسابقات الوطنية ببلدية الغائرة"), "education")
        self.assertEqual(g("تنظيم الأعمال الميدانية للقافلة الصحية لطب وجراحة العيون"), "health")
        self.assertEqual(g("تنفيذ الأعمال الخيرية للمنظمة: توزيعات مالية وسلال غذائية"), "charity")
        self.assertEqual(g("المشاركة في المؤتمر الدولي للسيرة النبوية"), "participation")
        self.assertEqual(g("تحصيل موارد مالية ثابتة عبر الاشتراكات الشهرية وحملات التبرع"), "finance")
        a = Achievement.objects.create(year="2026", text="تنظيم القافلة الصحية")
        self.assertEqual(a.category, "health")  # left empty -> guessed on save
        a.category = "other"; a.save()
        self.assertEqual(Achievement.objects.get(pk=a.pk).category, "other")  # a chosen type is kept
        html = self.client.get(reverse("achievements"), {"y": "2026"}).content.decode()
        self.assertIn("cat-other", html)
        self.assertIn('class="ach-cat"', html)
        home = self.client.get(reverse("home")).content.decode()
        self.assertIn('href="/achievements/?y=2025"', home)  # chart columns open their year
        self.assertIn('href="/achievements/?y=2026"', home)
        self.assertIn('href="%s"' % reverse("news"), home.split("جديد المكتب")[-1])
        self.login("media")  # the media officer picks the type and can filter by it
        page = self.client.get(reverse("manage", args=["achievements"]), {"category": "other"}).content.decode()
        self.assertIn("كل الأنواع", page)
        self.assertIn('name="category"', self.client.get(reverse("manage", args=["achievements"]), {"new": 1}).content.decode()
                      + self.client.get(reverse("manage", args=["achievements"]), {"edit": a.pk}).content.decode())

    def test_achievement_years_appear_by_themselves(self):
        import datetime
        from unittest import mock
        html = self.client.get(reverse("achievements")).content.decode()
        self.assertIn('href="?y=2026"', html)
        self.assertIn('href="?y=2025"', html)
        with mock.patch("django.utils.timezone.localdate", return_value=datetime.date(2027, 1, 1)):
            html = self.client.get(reverse("achievements")).content.decode()
            self.assertLess(html.index('href="?y=2027"'), html.index('href="?y=2026"'))
            from .models import Achievement
            self.assertIn("2027", dict(Achievement._meta.get_field("year").choices))
            r = self.client.get(reverse("achievements"), {"y": 2027})
            self.assertEqual(len(r.context["items"]), 0)

    def test_new_year_appears_everywhere_on_1_january(self):
        import datetime
        from unittest import mock
        from .middleware import NewYearMiddleware
        from .models import SubscriptionYear
        NewYearMiddleware._checked = None
        self.login("finance")
        with mock.patch("django.utils.timezone.localdate", return_value=datetime.date(2027, 1, 1)):
            html = self.client.get(reverse("finance")).content.decode()
            self.assertTrue(SubscriptionYear.objects.filter(year=2027).exists())  # schedule created by itself
            self.assertIn("y=2027", html)
            for res in ("payments", "donations", "ledger"):
                html = self.client.get(reverse("manage", args=[res])).content.decode()
                self.assertIn('value="2027"', html, res)
            self.assertIn("2027", self.client.get(reverse("schedule_admin")).content.decode())
            self.assertIn('href="?y=2027"', self.client.get(reverse("achievements")).content.decode())
        NewYearMiddleware._checked = None

    def test_manage_year_filter(self):
        from .seed_data import DONORS_2025, EXPENSE, INCOME
        sp = lambda n: f"{n:,}".replace(",", " ")
        self.login("finance")
        r = self.client.get(reverse("manage", args=["donations"]), {"y": 2025})
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn(sp(sum(a for _, a in DONORS_2025)), html)
        self.assertIn('value="2026"', html)
        # one year of the ledger: its opening balance counts
        html = self.client.get(reverse("manage", args=["ledger"]), {"y": 2026}).content.decode()
        self.assertIn(sp(sum(a for _, a in INCOME) - sum(a for _, a in EXPENSE)), html)

    def test_report_2025_and_all_years(self):
        from .report_2025 import is_carryover
        from .seed_data import DONORS_2025, EXPENSE, EXPENSE_2025, INCOME, INCOME_2025
        sp = lambda n: f"{n:,}".replace(",", " ")
        self.login("member")
        html = self.client.get(reverse("finance"), {"y": 2025}).content.decode()
        i25, o25 = sum(a for _, a in INCOME_2025), sum(a for _, a in EXPENSE_2025)
        for total in (sp(i25), sp(o25), sp(i25 - o25)):
            self.assertIn(total, html)
        self.assertEqual(sum(d.amount for d in Donation.objects.filter(year=2025)),
                         sum(a for _, a in DONORS_2025))
        # all years: the 2026 opening balance repeats 2025's leftover, so it is not added again
        html = self.client.get(reverse("finance")).content.decode()
        inc = i25 + sum(a for lbl, a in INCOME if not is_carryover(lbl))
        out = o25 + sum(a for _, a in EXPENSE)
        for total in (sp(inc), sp(out), sp(inc - out)):
            self.assertIn(total, html)
        # running the import again adds nothing
        from . import report_2025
        self.assertEqual(report_2025.load(), {"ledger": 0, "donations": 0})

    def test_two_year_achievements_count_for_2026(self):
        from .models import Achievement
        from .views import _achievements_chart
        a = Achievement.objects.create(year="both", text="إنجاز ممتد على السنتين")
        n = {y: Achievement.objects.filter(year=y).count() for y in ("2025", "2026", "both")}
        svg = _achievements_chart()
        self.assertIn(f"2026: {n['2026'] + n['both']} ", svg)
        if n["2025"]:
            self.assertIn(f"2025: {n['2025']} ", svg)
        self.assertNotIn(a.text, self.client.get(reverse("achievements"), {"y": "2025"}).content.decode())
        self.assertIn(a.text, self.client.get(reverse("achievements"), {"y": "2026"}).content.decode())

    def test_report_year_filter(self):
        import datetime
        from .models import LedgerEntry
        from .seed_data import INCOME
        sp = lambda n: f"{n:,}".replace(",", " ")
        LedgerEntry.objects.create(kind="in", label="بند قديم", amount=777000, date=datetime.date(2024, 3, 1))
        self.login("member")
        html = self.client.get(reverse("finance"), {"y": 2024}).content.decode()
        self.assertIn('href="?y=2024"', html)
        self.assertIn("رصيد سنة 2024", html)
        self.assertIn("777 000", html)
        self.assertNotIn(sp(sum(a for _, a in INCOME)), html)  # other years left out
        html = self.client.get(reverse("finance")).content.decode()  # all years by default
        from .report_2025 import is_carryover
        from .seed_data import INCOME_2025
        # 2024 is now the first year: the 2025 and 2026 opening balances are not added again
        self.assertIn(sp(777000 + sum(a for lbl, a in INCOME + INCOME_2025 if not is_carryover(lbl))), html)
        self.assertIn("الرصيد الحالي", html)
        self.assertEqual(self.client.get(reverse("finance"), {"y": "1990"}).status_code, 200)  # unknown year: all

    def test_pagination_keeps_filters(self):
        self.login("finance")
        r = self.client.get(reverse("finance_admin"), {"year": 2026, "status": "late"})
        self.assertEqual(len(r.context["rows"]), min(15, r.context["n_shown"]))
        last = r.context["rows"].paginator.num_pages
        self.assertGreater(last, 1)
        self.assertIn("?year=2026&amp;status=late&amp;page=2", r.content.decode())
        r2 = self.client.get(reverse("finance_admin"), {"year": 2026, "status": "late", "page": last})
        self.assertEqual(r2.context["rows"].number, last)
        self.assertEqual(len(r2.context["rows"]), r.context["n_shown"] - 15 * (last - 1))
        r3 = self.client.get(reverse("achievements"), {"page": 2})
        self.assertEqual(len(r3.context["items"]), 4)  # 12 achievements, 8 per page
        self.assertEqual(self.client.get(reverse("news"), {"page": 99}).status_code, 200)  # out of range -> last page

    def test_contact_page_removed(self):
        self.assertEqual(self.client.get("/contact/").status_code, 404)
        for page in ("home", "about", "login"):
            html = self.client.get(reverse(page)).content.decode()
            self.assertNotIn("تواصل معنا", html)
            self.assertNotIn("type=join", html)


class ManagementPagesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed", "--reset", "--no-file", stdout=io.StringIO())

    def login(self, username):
        self.client.force_login(User.objects.get(username=username))

    def test_only_admin_reaches_member_and_account_pages(self):
        for who in ("member", "finance", "media"):
            self.login(who)
            self.assertEqual(self.client.get(reverse("members_admin")).status_code, 403, who)
            self.assertEqual(self.client.get(reverse("accounts_admin")).status_code, 403, who)
        self.login("admin")
        self.assertEqual(self.client.get(reverse("members_admin")).status_code, 200)
        self.assertEqual(self.client.get(reverse("accounts_admin")).status_code, 200)

    def test_admin_adds_and_edits_member(self):
        self.login("admin")
        r = self.client.post(reverse("members_admin"), {"name": "عضو جديد", "phone": "22000000",
                                                         "category": 500, "active": "on", "joined": "2026-12-01"})
        self.assertEqual(r.status_code, 302)
        m = Member.objects.get(name="عضو جديد")
        self.client.post(reverse("members_admin"), {"id": m.pk, "name": "عضو جديد", "phone": "22000000",
                                                     "category": 1000, "joined": "2026-12-01"})
        m.refresh_from_db()
        self.assertEqual((m.category, m.active), (1000, False))
        html = self.client.get(reverse("members_admin"), {"q": "عضو جديد"}).content.decode()
        self.assertIn("عضو جديد", html)
        self.assertIn("موقوف", html)

    def test_admin_creates_account_with_role_and_member(self):
        self.login("admin")
        m = Member.objects.filter(user__isnull=True).first()
        r = self.client.post(reverse("accounts_admin"), {"username": "newfin", "full_name": "أمين المال",
                                                          "role": "مسؤول المالية", "member": m.pk, "is_active": "on"})
        self.assertEqual(r.status_code, 302)
        u = User.objects.get(username="newfin")
        self.assertTrue(u.is_staff)
        self.assertEqual(set(u.groups.values_list("name", flat=True)), {"مسؤول المالية", "عضو"})
        m.refresh_from_db()
        self.assertEqual(m.user, u)
        page = self.client.get(r["Location"]).content.decode()
        self.assertIn("لن تظهر مرة أخرى", page)  # temp password shown once
        self.assertNotIn("لن تظهر مرة أخرى", self.client.get(r["Location"]).content.decode())
        # demote to member: loses staff and finance group
        self.client.post(reverse("accounts_admin"), {"id": u.pk, "username": "newfin", "full_name": "أمين المال",
                                                      "role": "عضو", "member": m.pk, "is_active": "on"})
        u.refresh_from_db()
        self.assertFalse(u.is_staff)
        self.assertEqual(set(u.groups.values_list("name", flat=True)), {"عضو"})

    def test_duplicate_username_and_self_demotion_refused(self):
        self.login("admin")
        r = self.client.post(reverse("accounts_admin"), {"username": "finance", "full_name": "x", "role": "عضو"})
        self.assertContains(r, "اسم المستخدم هذا محجوز")
        me = User.objects.get(username="admin")
        self.client.post(reverse("accounts_admin"), {"id": me.pk, "username": "admin", "full_name": "x",
                                                      "role": "عضو", "is_active": "on"})
        self.assertTrue(me.groups.filter(name="المدير").exists())

    def test_password_reset_changes_password(self):
        self.login("admin")
        u = User.objects.get(username="member")
        old = u.password
        self.client.post(reverse("accounts_admin"), {"id": u.pk, "action": "reset"})
        u.refresh_from_db()
        self.assertNotEqual(u.password, old)


class SiteManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed", "--reset", "--no-file", stdout=io.StringIO())

    def login(self, username):
        self.client.force_login(User.objects.get(username=username))

    def get(self, res):
        return self.client.get(reverse("manage", args=[res])).status_code

    def test_roles(self):
        self.login("member")
        for res in ("payments", "donations", "ledger", "news", "achievements"):
            self.assertEqual(self.get(res), 403, res)
        self.login("finance")
        for res in ("payments", "donations", "ledger"):
            self.assertEqual(self.get(res), 200, res)
        self.assertEqual(self.get("news"), 403)
        self.login("media")
        self.assertEqual(self.get("news"), 200)
        self.assertEqual(self.get("achievements"), 200)
        self.assertEqual(self.get("donations"), 403)
        self.login("admin")
        for res in ("payments", "donations", "ledger", "news", "achievements"):
            self.assertEqual(self.get(res), 200, res)
        self.assertEqual(self.get("nope"), 404)

    def test_officers_no_longer_reach_django_admin(self):
        for who in ("admin", "finance", "media"):
            self.login(who)
            r = self.client.get("/admin/")
            self.assertEqual(r.status_code, 302, who)

    def test_finance_adds_edits_deletes_donation_admin_only_views(self):
        from .models import Donation
        self.login("finance")
        url = reverse("manage", args=["donations"])
        self.client.post(url, {"donor_name": "متبرع تجريبي", "amount": 5000, "campaign": "حملة", "date": "2026-12-01"})
        d = Donation.objects.get(donor_name="متبرع تجريبي")
        self.client.post(url, {"id": d.pk, "donor_name": "متبرع تجريبي", "amount": 7000, "campaign": "حملة", "date": "2026-12-01"})
        d.refresh_from_db()
        self.assertEqual(d.amount, 7000)
        self.assertContains(self.client.get(url, {"campaign": "حملة"}), "متبرع تجريبي")
        self.login("admin")
        self.assertEqual(self.client.post(url, {"id": d.pk, "action": "delete"}).status_code, 403)
        self.assertNotContains(self.client.get(url), "تعديل</a>")
        self.login("finance")
        self.client.post(url, {"id": d.pk, "action": "delete"})
        self.assertFalse(Donation.objects.filter(pk=d.pk).exists())

    def test_media_posts_news_with_author_and_payment_records_recorder(self):
        from .models import News
        self.login("media")
        self.client.post(reverse("manage", args=["news"]), {"title": "خبر تجريبي", "body": "نص", "published": "on"})
        n = News.objects.get(title="خبر تجريبي")
        self.assertEqual(n.author.username, "media")
        self.assertFalse(n.is_public)
        self.assertContains(self.client.get(reverse("manage", args=["news"]), {"is_public": "0"}), "خبر تجريبي")
        self.login("finance")
        m = Member.objects.filter(active=True).first()
        self.client.post(reverse("manage", args=["payments"]),
                         {"member": m.pk, "year": 2026, "installments": "1", "amount": "", "date": "2026-12-01"})
        p = Payment.objects.filter(member=m).first()
        self.assertEqual((p.recorded_by.username, p.amount), ("finance", m.installment_amount))


class MemberAccountsCommandTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed", "--reset", "--no-file", stdout=io.StringIO())

    def test_creates_accounts_for_members_without_one(self):
        import re
        import tempfile
        from pathlib import Path
        from django.test import override_settings
        before = Member.objects.filter(user__isnull=True).count()
        self.assertGreater(before, 0)
        with tempfile.TemporaryDirectory() as tmp, override_settings(BASE_DIR=tmp):
            call_command("create_member_accounts", stdout=io.StringIO())
            text = (Path(tmp) / "MEMBER_ACCOUNTS.md").read_text(encoding="utf-8")
            self.assertEqual(Member.objects.filter(user__isnull=True).count(), 0)
            m = Member.objects.filter(user__isnull=False).exclude(user__username__in=["admin","finance","media","member","visitor"]).order_by("-id").first()
            self.assertRegex(m.user.username, r"^[a-z]+[0-9]*$")
            pw = re.search(rf"`{m.user.username}` \| `([^`]+)`", text).group(1)
            self.assertTrue(self.client.login(username=m.user.username, password=pw))
            self.assertTrue(m.user.groups.filter(name="عضو").exists())
            out = io.StringIO()
            call_command("create_member_accounts", stdout=out)  # second run: nothing new
            self.assertIn("Nothing created", out.getvalue())
            call_command("accounts_pdf", stdout=io.StringIO())
            self.assertTrue((Path(tmp) / "MEMBER_ACCOUNTS.pdf").read_bytes().startswith(b"%PDF"))


# ---------------------------------------------------------------------------
# Subscription schedule and automatic reminders
# ---------------------------------------------------------------------------
import datetime as _dt
from decimal import Decimal as _D

from django.contrib.auth.models import Group

from . import roles as _roles
from . import subscriptions as subs
from .models import Installment, News, Reminder, SubscriptionYear


class SubscriptionScheduleTests(TestCase):
    Y = 2031  # a year with no other data, so dates are always passed explicitly

    @classmethod
    def setUpTestData(cls):
        for name in (_roles.MEMBER, _roles.FINANCE, _roles.ADMIN):
            Group.objects.get_or_create(name=name)
        cls.plan = subs.create_plan(cls.Y)
        cls.i1, cls.i2, cls.i3 = cls.plan.installments.all()
        cls.users, cls.members = {}, {}
        for key, cat in (("paid", 1000), ("late", 1000), ("half", 500)):
            u = User.objects.create_user(key, password="x")
            u.groups.add(Group.objects.get(name=_roles.MEMBER))
            cls.members[key] = Member.objects.create(name=f"عضو {key}", category=cat, user=u)
            cls.users[key] = u
        cls.inactive = Member.objects.create(name="عضو موقوف", active=False)
        fin = User.objects.create_user("fin", password="x", is_staff=True)
        fin.groups.add(Group.objects.get(name=_roles.FINANCE))
        cls.users["fin"] = fin
        Payment.objects.create(member=cls.members["paid"], year=cls.Y, installments=1)
        Payment.objects.create(member=cls.members["half"], year=cls.Y, installments=_D("0.5"))

    def d(self, m, day):
        return _dt.date(self.Y, m, day)

    def visible_titles(self, key):
        self.client.force_login(self.users[key])
        from .views import _visible_news
        # only the test years: a page view may also run today's real reminders (fallback trigger)
        return list(_visible_news(self.users[key]).filter(reminder__installment__plan__year__gte=self.Y)
                    .values_list("reminder__kind", "reminder__installment__number"))

    # ----- schedule -----
    def test_default_plan(self):
        self.assertEqual([i.start_date for i in (self.i1, self.i2, self.i3)],
                         [self.d(1, 1), self.d(5, 1), self.d(9, 1)])
        self.assertEqual([i.end_date for i in (self.i1, self.i2, self.i3)],
                         [self.d(4, 30), self.d(8, 31), self.d(12, 31)])
        self.assertEqual((self.i1.reminder_first, self.i1.reminder_second, self.i1.reminder_final),
                         (self.d(1, 1), self.d(4, 20), self.d(4, 27)))
        self.assertEqual((self.i1.amount_1000, self.i1.amount_500), (4000, 2000))
        # same amounts as the historical rule: category x 4 months
        self.assertEqual(Payment.objects.get(member=self.members["paid"]).amount, 4000)
        self.assertEqual(Payment.objects.get(member=self.members["half"]).amount, 1000)

    def test_due_matches_old_rule_for_a_past_year(self):
        m = self.members["paid"]
        before = m.year_due(2020)
        subs.create_plan(2020)
        self.assertEqual(m.year_due(2020), before)

    def test_payment_amount_follows_custom_schedule(self):
        Installment.objects.filter(pk=self.i2.pk).update(amount_1000=6000)
        p = Payment.objects.create(member=self.members["late"], year=self.Y, installments=2)
        self.assertEqual(p.amount, 4000 + 6000)

    def test_member_installment_states(self):
        rows = subs.member_installments(self.members["paid"], self.plan, self.d(5, 15))
        self.assertEqual([r["state"] for r in rows], ["paid", "open", "upcoming"])
        rows = subs.member_installments(self.members["late"], self.plan, self.d(6, 15))
        self.assertEqual([r["state"] for r in rows], ["late", "open", "upcoming"])  # 4 months to pay
        rows = subs.member_installments(self.members["late"], self.plan, self.d(9, 15))
        self.assertEqual([r["state"] for r in rows], ["late", "late", "open"])
        self.assertEqual(rows[0]["remaining"], 4000)
        half = subs.member_installments(self.members["half"], self.plan, self.d(1, 10))[0]
        self.assertTrue(half["partial"])
        self.assertEqual((half["state"], half["remaining"]), ("open", 1000))

    # ----- reminders -----
    def test_first_reminder_only_for_unpaid_and_once(self):
        created = subs.run_reminders(self.d(1, 1))
        self.assertEqual([(r.installment.number, r.kind) for r in created], [(1, Reminder.FIRST)])
        self.assertEqual(created[0].recipients, 2)  # late + half; not paid, not the inactive member
        self.assertFalse(created[0].news.is_public)
        self.assertIn(str(self.Y), created[0].news.body)
        self.assertIn("الأولى", created[0].news.body)
        self.assertEqual(subs.run_reminders(self.d(1, 1)), [])  # no duplicate
        self.assertEqual(subs.run_reminders(self.d(1, 5)), [])
        self.assertEqual(Reminder.objects.filter(installment__plan__year__gte=self.Y).count(), 1)
        self.assertEqual(self.visible_titles("late"), [(Reminder.FIRST, 1)])
        self.assertEqual(self.visible_titles("half"), [(Reminder.FIRST, 1)])
        self.assertEqual(self.visible_titles("paid"), [])
        self.assertEqual(self.visible_titles("fin"), [])  # not a member

    def test_reminder_disappears_after_payment(self):
        subs.run_reminders(self.d(1, 1))
        self.client.force_login(self.users["late"])
        self.assertIn("تذكير بالاشتراكات", self.client.get(reverse("news")).content.decode())
        Payment.objects.create(member=self.members["late"], year=self.Y, installments=1)
        self.assertEqual(self.visible_titles("late"), [])
        self.assertNotIn("الدفعة الأولى من اشتراكات سنة", self.client.get(reverse("news")).content.decode())
        # the announcement and its log stay for the bureau
        self.assertEqual(Reminder.objects.filter(installment__plan__year__gte=self.Y).count(), 1)
        self.assertTrue(News.objects.filter(reminder__isnull=False).exists())
        # partial payment does not hide it
        self.assertEqual(self.visible_titles("half"), [(Reminder.FIRST, 1)])

    def test_second_and_final_reminders_and_only_latest_shown(self):
        subs.run_reminders(self.d(1, 1))
        Payment.objects.create(member=self.members["half"], year=self.Y, installments=_D("0.5"))
        second = subs.run_reminders(self.d(4, 20))
        self.assertEqual([(r.kind, r.recipients) for r in second], [(Reminder.SECOND, 1)])  # only "late" now
        final = subs.run_reminders(self.d(4, 27))
        self.assertEqual([r.kind for r in final], [Reminder.FINAL])
        self.assertEqual(self.visible_titles("late"), [(Reminder.FINAL, 1)])
        self.assertEqual(self.visible_titles("half"), [])
        self.assertEqual(subs.run_reminders(self.d(4, 29)), [])

    def test_missed_reminders_are_not_posted_late(self):
        # task down from 1 January until 25 April: only the second reminder, not the first too
        self.assertEqual([(r.installment.number, r.kind) for r in subs.run_reminders(self.d(4, 25))],
                         [(1, Reminder.SECOND)])
        # down again until 8 May: installment 1's final window is over, only installment 2 starts
        self.assertEqual([(r.installment.number, r.kind) for r in subs.run_reminders(self.d(5, 8))],
                         [(2, Reminder.FIRST)])

    def test_changed_dates_are_followed(self):
        Installment.objects.filter(pk=self.i1.pk).update(reminder_first=self.d(1, 10))
        self.assertEqual(subs.run_reminders(self.d(1, 5)), [])
        self.assertEqual(len(subs.run_reminders(self.d(1, 10))), 1)
        Installment.objects.filter(pk=self.i1.pk).update(reminder_first=self.d(1, 12))
        self.assertEqual(subs.run_reminders(self.d(1, 12)), [])  # already sent, not repeated

    def test_auto_reminders_off(self):
        SubscriptionYear.objects.filter(pk=self.plan.pk).update(auto_reminders=False)
        self.assertEqual(subs.run_reminders(self.d(1, 1)), [])

    def test_no_reminder_when_everyone_paid(self):
        for k in ("late", "half"):
            Payment.objects.create(member=self.members[k], year=self.Y, installments=1)
        self.assertEqual(subs.run_reminders(self.d(1, 1)), [])

    def test_years_do_not_mix(self):
        other = subs.create_plan(self.Y + 1)
        Payment.objects.create(member=self.members["late"], year=self.Y, installments=3)
        subs.run_reminders(_dt.date(self.Y + 1, 1, 1))
        r = Reminder.objects.get(installment__plan=other)
        self.assertEqual(r.installment.number, 1)
        self.assertEqual(self.visible_titles("late"), [(Reminder.FIRST, 1)])  # paid Y, not Y+1

    def test_cannot_remove_installment_with_reminders(self):
        subs.run_reminders(self.d(9, 1))
        with self.assertRaises(ValueError):
            subs.set_installment_count(self.plan, 2)
        subs.set_installment_count(self.plan, 4)
        self.assertEqual(self.plan.installments.count(), 4)

    def test_command(self):
        out = io.StringIO()
        call_command("send_reminders", stdout=out)
        self.assertIn("OK", out.getvalue())

    def test_fix_installment_periods(self):
        # an old-style schedule (pay in the first month) and one date edited by hand
        old = {1: (self.d(1, 1), self.d(1, 31)), 2: (self.d(5, 1), self.d(5, 31)), 3: (self.d(9, 1), self.d(9, 15))}
        for inst in (self.i1, self.i2, self.i3):
            s, e = old[inst.number]
            Installment.objects.filter(pk=inst.pk).update(start_date=s, end_date=e, reminder_second=e)
        out = io.StringIO()
        call_command("fix_installment_periods", stdout=out)  # dry run changes nothing
        self.assertIn("2 installment(s) to change", out.getvalue())
        self.assertEqual(Installment.objects.get(pk=self.i1.pk).end_date, self.d(1, 31))
        call_command("fix_installment_periods", "--apply", stdout=io.StringIO())
        i1, i2, i3 = (Installment.objects.get(pk=i.pk) for i in (self.i1, self.i2, self.i3))
        self.assertEqual((i1.end_date, i1.reminder_second, i1.reminder_final),
                         (self.d(4, 30), self.d(4, 20), self.d(4, 27)))
        self.assertEqual(i2.end_date, self.d(8, 31))
        self.assertEqual(i3.end_date, self.d(9, 15))  # custom date kept
        self.assertEqual(Payment.objects.filter(member=self.members["paid"]).count(), 1)

    # ----- pages -----
    def test_member_space_shows_installments(self):
        self.client.force_login(self.users["half"])
        html = self.client.get(reverse("my_space")).content.decode()
        self.assertEqual(self.client.get(reverse("schedule_admin")).status_code, 403)
        self.assertIn("اشتراكاتي حسب السنة", html)
        self.assertNotIn("سجل دفعاتي", html)

    def test_member_space_years(self):
        """Years are closed rows; a year appears on its 1 January, not before; saved data moves down."""
        import datetime
        from unittest import mock
        m, u, url = self.members["half"], self.users["half"], reverse("my_space")
        Payment.objects.create(member=m, year=self.Y + 1, installments=1, amount=2000, date=self.d(1, 1))
        subs.create_plan(self.Y + 1)
        self.client.force_login(u)
        row = f'<details class="yr-row"><summary>{self.Y + 1}</summary>'
        with mock.patch("django.utils.timezone.localdate", return_value=self.d(12, 31)):
            html = self.client.get(url).content.decode()
        self.assertNotIn(row, html)
        self.assertNotIn(f"دفعات {self.Y + 1}", html)
        self.assertIn("مسددة مسبقاً (عددها: 1)", html)
        self.assertEqual(html.count(f'<details class="yr-row"><summary>{self.Y}</summary>'), 1)
        with mock.patch("django.utils.timezone.localdate", return_value=datetime.date(self.Y + 1, 1, 1)):
            html = self.client.get(url).content.decode()
        self.assertEqual(html.count(row), 1)
        self.assertIn(f"دفعات {self.Y + 1}", html)
        self.assertNotIn("مسددة مسبقاً", html)
        # the three installments of the year: closed rows with their state visible
        self.assertEqual(html.count('<summary>الدفعة '), 3)
        self.assertIn('<summary>الدفعة الثالثة <span class="yr-state"><span class="pill brown">لم تبدأ بعد', html)
        # donations by year (always listed, with a message when there are none)
        self.assertIn("لا توجد تبرعات مسجلة باسمك", html)
        from .models import Donation
        Donation.objects.create(donor_name=m.name, member=m, amount=7000, year=self.Y, date=self.d(3, 1))
        with mock.patch("django.utils.timezone.localdate", return_value=self.d(12, 31)):
            html = self.client.get(url).content.decode()
        self.assertEqual(html.count(f'<details class="yr-row"><summary>{self.Y}</summary>'), 2)
        self.assertNotIn("لا توجد تبرعات", html)
        self.assertNotIn("/receipt/", html)  # the year shows its totals and statement only
        # my data: a form at the top until the phone is saved, then at the bottom with an edit button
        Member.objects.filter(pk=m.pk).update(phone="")
        html = self.client.get(url).content.decode()
        self.assertNotIn("✎ تعديل", html)
        self.assertLess(html.index("بياناتي</h3>"), html.index("اشتراكاتي حسب السنة"))
        self.assertRedirects(self.client.post(url, {"phone": "22334455"}), url)
        html = self.client.get(url).content.decode()
        self.assertIn("✎ تعديل", html)
        self.assertEqual(html.count("بياناتي</h3>"), 1)
        self.assertGreater(html.index("بياناتي</h3>"), html.index("اشتراكاتي حسب السنة"))

    def test_schedule_page(self):
        self.client.force_login(self.users["fin"])
        url = reverse("schedule_admin") + f"?year={self.Y}"
        html = self.client.get(url).content.decode()
        self.assertIn("الدفعة الأولى", html)
        self.assertIn("عضو late", html)  # in the unpaid list
        data = {"action": "installments", "year": self.Y, "form-TOTAL_FORMS": 3, "form-INITIAL_FORMS": 3}
        for n, i in enumerate((self.i1, self.i2, self.i3)):
            for f in ("amount_500", "amount_1000", "start_date", "end_date", "reminder_first",
                      "reminder_second", "reminder_final"):
                v = getattr(i, f)
                data[f"form-{n}-{f}"] = v.isoformat() if hasattr(v, "isoformat") else v
            data[f"form-{n}-id"] = i.pk
        bad = dict(data, **{"form-0-end_date": self.d(1, 1).isoformat(),
                            "form-0-start_date": self.d(1, 15).isoformat()})
        r = self.client.post(reverse("schedule_admin"), bad)
        self.assertEqual(r.status_code, 200)  # errors shown, nothing saved
        self.i1.refresh_from_db()
        self.assertEqual(self.i1.start_date, self.d(1, 1))
        good = dict(data, **{"form-1-amount_1000": 5000})
        self.assertEqual(self.client.post(reverse("schedule_admin"), good).status_code, 302)
        self.i2.refresh_from_db()
        self.assertEqual(self.i2.amount_1000, 5000)
        r = self.client.post(reverse("schedule_admin"), {"action": "settings", "year": self.Y, "count": 3})
        self.assertFalse(SubscriptionYear.objects.get(pk=self.plan.pk).auto_reminders)
        r = self.client.post(reverse("schedule_admin"), {"action": "create_year", "new_year": self.Y + 3, "count": 4})
        self.assertEqual(SubscriptionYear.objects.get(year=self.Y + 3).installments.count(), 4)


class CronEndpointTests(TestCase):
    TOKEN = "t" * 32

    def test_cron_endpoint(self):
        import os
        from unittest import mock
        url = reverse("cron_reminders", args=[self.TOKEN])
        with mock.patch.dict(os.environ, {"CRON_TOKEN": ""}):
            self.assertEqual(self.client.get(url).status_code, 404)  # disabled without a token
        with mock.patch.dict(os.environ, {"CRON_TOKEN": self.TOKEN}):
            self.assertEqual(self.client.get(reverse("cron_reminders", args=["x" * 32])).status_code, 404)
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.content.startswith(b"OK"))
            self.assertTrue(SubscriptionYear.objects.exists())  # the job ran


# ---------------------------------------------------------------------------
# Platform improvements (December 2026)
# ---------------------------------------------------------------------------
import tempfile as _tempfile
from pathlib import Path as _Path

from django.test import override_settings

from .models import AccountFlag, AuditLog, Message


class ImprovementsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed", "--reset", "--no-file", stdout=io.StringIO())
        cls.member_user = User.objects.get(username="member")
        cls.m = cls.member_user.member
        cls.fin = User.objects.get(username="finance")

    def login(self, u):
        self.client.force_login(u if isinstance(u, User) else User.objects.get(username=u))

    # 1. temporary password must be changed
    def test_forced_password_change(self):
        AccountFlag.require_change(self.member_user)
        self.login(self.member_user)
        r = self.client.get(reverse("my_space"))
        self.assertRedirects(r, reverse("password_change"))
        self.assertEqual(self.client.get(reverse("password_change")).status_code, 200)
        r = self.client.post(reverse("password_change"), {"old_password": "x", "new_password1": "Zeinebi-2027!",
                                                           "new_password2": "Zeinebi-2027!"})
        self.member_user.set_password("x"); self.member_user.save()
        self.login(self.member_user)
        r = self.client.post(reverse("password_change"), {"old_password": "x", "new_password1": "Zeinebi-2027!",
                                                           "new_password2": "Zeinebi-2027!"})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(AccountFlag.objects.get(user=self.member_user).must_change_password)
        self.assertEqual(self.client.get(reverse("my_space")).status_code, 200)

    def test_new_accounts_are_flagged(self):
        with _tempfile.TemporaryDirectory() as d, override_settings(BASE_DIR=_Path(d)):
            call_command("create_member_accounts", stdout=io.StringIO())
        made = User.objects.filter(member__isnull=False).exclude(pk=self.member_user.pk)
        self.assertTrue(made.exists())
        self.assertTrue(all(u.flags.must_change_password for u in made))

    # 2. payments are cancelled, never deleted
    def test_payment_cancel_keeps_record(self):
        p = Payment.objects.create(member=self.m, year=2026, installments=1)
        paid_before = self.m.year_paid(2026)
        self.login(self.fin)
        url = reverse("manage", args=["payments"])
        self.client.post(url, {"id": p.pk, "action": "delete"})
        self.assertTrue(Payment.all_objects.filter(pk=p.pk, cancelled=False).exists())  # delete refused
        self.client.post(url, {"id": p.pk, "action": "cancel", "reason": ""})
        self.assertFalse(Payment.all_objects.get(pk=p.pk).cancelled)  # reason required
        self.client.post(url, {"id": p.pk, "action": "cancel", "reason": "مسجلة مرتين"})
        p = Payment.all_objects.get(pk=p.pk)
        self.assertTrue(p.cancelled)
        self.assertEqual(p.cancelled_by, self.fin)
        self.assertEqual(self.m.year_paid(2026), paid_before - p.amount)
        self.assertIn("مسجلة مرتين", self.client.get(url).content.decode())
        # 3. logged
        self.assertTrue(AuditLog.objects.filter(action="إلغاء دفعة", user=self.fin).exists())
        self.login(self.member_user)
        self.assertEqual(self.client.get(reverse("my_space")).status_code, 200)

    def test_audit_page_admin_only(self):
        self.login(self.fin)
        self.client.post(reverse("finance_admin"), {"member": self.m.pk, "year": 2026, "installments": 1,
                                                   "date": "2026-12-01"})
        self.assertTrue(AuditLog.objects.filter(action="تسجيل دفعة").exists())
        self.assertEqual(self.client.get(reverse("audit")).status_code, 403)
        self.login("admin")
        html = self.client.get(reverse("audit")).content.decode()
        self.assertIn("تسجيل دفعة", html)

    # 4. backup
    def test_daily_backup(self):
        import datetime
        from django.db import connection
        from .backup import backup_db
        with _tempfile.TemporaryDirectory() as d, override_settings(BACKUP_DIR=_Path(d) / "b"):
            if connection.vendor != "sqlite" or ":memory:" in str(connection.settings_dict["NAME"]) \
                    or "mode=memory" in str(connection.settings_dict["NAME"]):
                self.skipTest("in-memory test database")
            first = backup_db(today=datetime.date(2027, 1, 1))
            self.assertTrue(first and first.exists())
            self.assertIsNone(backup_db(today=datetime.date(2027, 1, 1)))  # already one today
            self.assertIsNotNone(backup_db(today=datetime.date(2027, 1, 2)))
            for day in range(3, 25):
                backup_db(today=datetime.date(2027, 1, day))
            from .backup import backups
            self.assertEqual(len(backups()), 14)  # the oldest are removed

    # 5. receipts
    def test_receipt_access(self):
        p = Payment.objects.filter(member=self.m).first() or Payment.objects.create(member=self.m, year=2026, installments=1)
        url = reverse("receipt", args=[p.pk])
        self.login(self.member_user)
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b"%PDF"))
        other = Payment.objects.exclude(member=self.m).first()
        self.assertEqual(self.client.get(reverse("receipt", args=[other.pk])).status_code, 403)
        self.login(self.fin)
        self.assertEqual(self.client.get(reverse("receipt", args=[other.pk])).status_code, 200)

    # 6. member summary on the dashboard
    def test_member_dashboard_summary(self):
        self.login(self.member_user)
        html = self.client.get(reverse("dashboard")).content.decode()
        self.assertTrue("المبلغ المستحق عليك حالياً" in html or "لا توجد مبالغ مستحقة عليك حالياً" in html)
        self.assertIn("آخر إعلان", html)
        self.assertIn("آخر دفعة سددتها", html)
        self.assertNotIn("/receipt/", html)  # date and amount only, no receipt button

    # 7. password request
    def test_password_request(self):
        r = self.client.post(reverse("password_request"), {"username": "member", "name": "عضو", "phone": "22000000"})
        self.assertRedirects(r, reverse("login"))
        msg = Message.objects.get(kind=Message.RESET)
        self.assertIn("[member]", msg.body)
        self.login("media")
        self.assertNotIn("طلب كلمة مرور جديدة", self.client.get(reverse("inbox")).content.decode())
        self.login("admin")
        self.assertIn("طلب كلمة مرور جديدة", self.client.get(reverse("inbox")).content.decode())
        # a reset by the director closes the request
        self.client.post(reverse("accounts_admin"), {"id": self.member_user.pk, "action": "reset"})
        msg.refresh_from_db()
        self.assertTrue(msg.handled)
        self.assertTrue(AccountFlag.objects.get(user=self.member_user).must_change_password)

    # 9-10. stats and annual report
    def test_stats_and_report(self):
        self.login("admin")
        self.assertEqual(self.client.get(reverse("stats")).status_code, 200)
        html = self.client.get(reverse("annual_report", args=[2026])).content.decode()
        self.assertIn("التقرير المالي لسنة 2026", html)
        self.login(self.member_user)
        self.assertEqual(self.client.get(reverse("annual_report", args=[2026])).status_code, 403)

    # charts (statistics, financial report, member space, home)
    def test_charts(self):
        from . import charts as ch
        svg = ch.bars(["2025", "2026"], [("x", [3, 0], ch.BLUE)])
        self.assertIn('<svg class="chart"', svg)
        self.assertNotRegex(svg, r'=[0-9.]+/>')  # every attribute quoted (an unquoted one breaks the SVG)
        self.assertIn("لا توجد بيانات", ch.bars([], []))
        self.assertIn("polyline", ch.lines(["a", "b", "c"], [("n", [0, -5000, 2000], ch.GREEN, False)]))
        self.assertIn("1\u202f000", ch.donut([("a", 1000, ch.RED), ("b", 0, ch.BLUE)], "x"))
        self.login("admin")
        html = self.client.get(reverse("stats")).content.decode()
        for title in ("منحنى التحصيل", "حالة الأعضاء", "توزيع المتأخرات", "مقارنة السنوات", "الفئات",
                      "النفقات حسب البند", "تطور الصافي", "أثر التذكيرات"):
            self.assertIn(title, html)
        self.assertGreaterEqual(html.count('<svg class="chart"'), 7)
        self.login(self.member_user)
        html = self.client.get(reverse("finance")).content.decode()
        self.assertEqual(html.count('<svg class="chart"'), 1)  # all years: the monthly chart only
        self.assertNotIn("حسب البند</h3>", html)
        y = Payment.objects.values_list("year", flat=True).first() or timezone.localdate().year
        html = self.client.get(reverse("finance") + f"?y={y}").content.decode()
        self.assertGreaterEqual(html.count('<svg class="chart"'), 3)
        html = self.client.get(reverse("my_space")).content.decode()
        self.assertNotIn("تقدمي في", html)
        self.assertIn("المبالغ المسددة عبر السنوات", html)
        self.assertGreaterEqual(html.count('<svg class="chart"'), 1)
        self.client.logout()
        html = self.client.get(reverse("home")).content.decode()
        self.assertIn("إنجازاتنا عبر السنين", html)
        self.assertIn("data-count", html)
        self.assertNotIn("الرصيد", html.split("إنجازاتنا عبر السنين")[1])  # no money figures for visitors

    # 11. whatsapp
    def test_whatsapp_links(self):
        from .templatetags.core_extras import wa_link, wa_phone
        self.assertEqual(wa_phone("22 33 44 55"), "22222334455")
        self.assertEqual(wa_phone("00222 22334455"), "22222334455")
        self.assertEqual(wa_phone(""), "")
        self.assertTrue(wa_link("22334455", "سلام").startswith("https://wa.me/22222334455?text="))

    # 12. archive
    def test_news_archive(self):
        import datetime
        from django.utils import timezone
        old = News.objects.create(title="خبر قديم جدا", body="x", is_public=True,
                                  created=timezone.now() - datetime.timedelta(days=500))
        self.assertNotIn(old.title, self.client.get(reverse("news")).content.decode())
        self.assertIn(old.title, self.client.get(reverse("news") + "?archive=1").content.decode())

    # 13. pictures
    def test_achievement_picture_is_resized(self):
        from io import BytesIO
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        from .models import Achievement
        buf = BytesIO()
        Image.new("RGB", (3000, 2000), (200, 30, 30)).save(buf, "PNG")
        with _tempfile.TemporaryDirectory() as d, override_settings(MEDIA_ROOT=d):
            self.login("media")
            r = self.client.post(reverse("manage", args=["achievements"]), {
                "year": "2026", "text": "إنجاز بصورة", "text_fr": "", "order": 1,
                "image": SimpleUploadedFile("photo.png", buf.getvalue(), content_type="image/png")})
            self.assertEqual(r.status_code, 302)
            a = Achievement.objects.get(text="إنجاز بصورة")
            self.assertTrue(a.image.name.endswith(".jpg"))
            with Image.open(a.image.path) as im:
                self.assertLessEqual(max(im.size), 1600)
            self.assertIn(a.image.url, self.client.get(reverse("achievements")).content.decode())

    # 14. SEO
    def test_seo(self):
        html = self.client.get(reverse("home")).content.decode()
        self.assertIn('property="og:image"', html)
        self.assertIn('name="description"', html)
        self.assertNotIn('name="robots"', html)
        self.assertIn("Disallow: /manage/", self.client.get("/robots.txt").content.decode())
        self.assertIn("<urlset", self.client.get("/sitemap.xml").content.decode())
        self.login(self.member_user)
        self.assertIn('content="noindex"', self.client.get(reverse("dashboard")).content.decode())


from django.utils import timezone  # noqa: E402

from .models import LedgerEntry  # noqa: E402


class SiteReviewTests(TestCase):
    """Full-site review (Dec 2026): error pages, login limit, dashboard, statement, bulk payments..."""

    @classmethod
    def setUpTestData(cls):
        call_command("seed", "--reset", "--no-file", stdout=io.StringIO())

    def login(self, username):
        self.client.force_login(User.objects.get(username=username))

    def test_error_pages_are_arabic(self):
        r = self.client.get("/no-such-page/")
        self.assertEqual(r.status_code, 404)
        html = r.content.decode()
        self.assertIn("الصفحة غير موجودة", html)
        self.assertIn('href="/"', html)
        self.login("member")
        r = self.client.get(reverse("members_admin"))
        self.assertEqual(r.status_code, 403)
        self.assertIn("ليس لديك صلاحية الوصول", r.content.decode())
        from django.template.loader import render_to_string
        self.assertIn("حدث خطأ مؤقت", render_to_string("500.html"))

    def test_login_locked_after_wrong_passwords(self):
        url = reverse("login")
        for _ in range(5):
            r = self.client.post(url, {"username": "member", "password": "wrong-password"})
            self.assertIn("غير صحيحة", r.content.decode())
        u = User.objects.get(username="member")
        u.set_password("Right-pass-2026")
        u.save()
        r = self.client.post(url, {"username": "member", "password": "Right-pass-2026"})
        self.assertEqual(r.status_code, 200)  # still locked, even with the right password
        self.assertIn("تم إيقاف تسجيل الدخول مؤقتاً", r.content.decode())
        self.assertFalse(r.wsgi_request.user.is_authenticated)
        from django.core.cache import cache
        cache.clear()
        r = self.client.post(url, {"username": "member", "password": "Right-pass-2026"})
        self.assertEqual(r.status_code, 302)  # unlocked after the waiting time

    def test_footer_manifest_and_small_logo(self):
        html = self.client.get(reverse("home")).content.decode()
        self.assertIn(f"© {timezone.localdate().year}", html)
        self.assertIn("logo-sm.webp", html)
        self.assertIn('rel="manifest"', html)
        r = self.client.get(reverse("manifest"))
        self.assertEqual(r.status_code, 200)
        import json
        data = json.loads(r.content.decode())
        self.assertEqual(data["display"], "standalone")
        self.assertEqual(len(data["icons"]), 3)

    def test_dashboard_attention_panel(self):
        self.login("admin")
        Message.objects.create(kind=Message.RESET, name="عضو", phone="22000000", body="طلب")
        html = self.client.get(reverse("dashboard")).content.decode()
        self.assertIn("يحتاج انتباهك", html)
        self.assertIn("طلبات كلمة مرور قيد الانتظار", html)
        self.assertIn("tile-badge", html)
        self.login("finance")
        html = self.client.get(reverse("dashboard")).content.decode()
        self.assertIn("أعضاء عليهم متأخرات", html)
        self.assertNotIn("طلبات كلمة مرور قيد الانتظار", html)
        self.login("member")
        self.assertNotIn("يحتاج انتباهك", self.client.get(reverse("dashboard")).content.decode())

    def test_inbox_filters(self):
        Message.objects.create(kind=Message.RESET, name="أ", body="طلب", handled=False)
        Message.objects.create(kind=Message.RESET, name="ب", body="طلب", handled=True)
        self.login("admin")
        r = self.client.get(reverse("inbox"), {"kind": "reset", "state": "open"})
        self.assertEqual([m.name for m in r.context["items"]], ["أ"])
        r = self.client.get(reverse("inbox"), {"state": "done"})
        self.assertTrue(all(m.handled for m in r.context["items"]))

    def test_member_statement_pdf(self):
        self.login("member")
        year = timezone.localdate().year
        r = self.client.get(reverse("my_statement", args=[year]))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b"%PDF"))
        self.assertIn(reverse("my_statement", args=[year]), self.client.get(reverse("my_space")).content.decode())
        # the usual year fits on one page; amounts keep their order inside an Arabic sentence
        from bidi.algorithm import get_display
        from .receipts import _money
        from .statement import _draw
        m = User.objects.get(username="member").member
        self.assertEqual(_draw(m, year, 0)[1], 1)
        self.assertEqual(_draw(m, year - 1, 0)[1], 1)
        self.assertIn("12\u00a0000", get_display(f"المبلغ {_money(12000)} أوقية"))
        self.login("media")  # no member linked to this account
        if not hasattr(User.objects.get(username="media"), "member"):
            self.assertEqual(self.client.get(reverse("my_statement", args=[year])).status_code, 403)

    def test_bulk_payments(self):
        year = timezone.localdate().year
        url = reverse("bulk_payments")
        self.login("admin")  # the director sees the money but does not record it
        self.assertEqual(self.client.get(url).status_code, 403)
        self.login("finance")
        r = self.client.get(url, {"year": year})
        self.assertEqual(r.status_code, 200)
        rows = r.context["rows"][:2]
        self.assertEqual(len(rows), 2)
        before = Payment.objects.count()
        data = {"year": year, "date": timezone.localdate().isoformat(), "note": "اجتماع",
                "m": [rows[0]["m"].pk, rows[1]["m"].pk],
                f"u_{rows[0]['m'].pk}": rows[0]["opts"][0][0], f"u_{rows[1]['m'].pk}": "99"}
        r = self.client.post(url, data)
        self.assertEqual(Payment.objects.count(), before)  # a wrong count stops everything
        self.assertIn("عدد الدفعات غير صحيح", r.content.decode())
        data[f"u_{rows[1]['m'].pk}"] = rows[1]["opts"][0][0]
        r = self.client.post(url, data)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Payment.objects.count(), before + 2)
        p = Payment.objects.filter(member=rows[0]["m"]).order_by("-id").first()
        self.assertEqual(p.amount, rows[0]["opts"][0][1])
        self.assertEqual(p.note, "اجتماع")
        self.assertTrue(AuditLog.objects.filter(details__contains="تسجيل جماعي").exists())

    def test_group_message_and_form_jump(self):
        self.login("finance")
        html = self.client.get(reverse("schedule_admin")).content.decode()
        self.assertIn("رسالة تذكير للمجموعة", html)
        self.assertIn("يرجى السداد لدى المسؤول المالي", html)
        html = self.client.get(reverse("manage", args=["ledger"])).content.decode()
        self.assertIn('id="form"', html)
        self.assertIn('href="#form"', html)
        self.assertIn('aria-label="بحث في', html)
        p = LedgerEntry.objects.first()
        html = self.client.get(reverse("manage", args=["ledger"]), {"edit": p.pk}).content.decode()
        self.assertIn("data-focus", html)


class RealPaymentDatesTests(TestCase):
    """Payment date (when the member paid) is never invented and never mixed with the due date."""

    @classmethod
    def setUpTestData(cls):
        call_command("seed", "--reset", "--no-file", stdout=io.StringIO())

    def setUp(self):
        self.Y = 2031
        subs.create_plan(self.Y)
        self.a = Member.objects.create(name="عضو أ", category=500, joined=_dt.date(2031, 1, 1))
        self.b = Member.objects.create(name="عضو ب", category=1000, joined=_dt.date(2031, 1, 1))

    def test_imported_payments_have_no_invented_date(self):
        imported = Payment.objects.filter(recorded_by__isnull=True, note__contains="تقرير")
        self.assertTrue(imported.exists())
        self.assertFalse(imported.filter(date__isnull=False).exists())
        p = imported.first()
        self.assertEqual(p.receipt_no, f"R-{p.year}-{p.pk:05d}")  # receipt numbers unchanged
        self.assertTrue(p.date_label.startswith("تقديري: "))  # estimated month, never a real date

    def test_migration_clears_only_placeholder_dates(self):
        import importlib
        mig = importlib.import_module("core.migrations.0010_payment_real_dates")
        from django.apps import apps
        u = User.objects.get(username="finance")
        fake = Payment.objects.create(member=self.a, year=2025, installments=1, date=_dt.date(2025, 12, 31), note="من تقرير 2025")
        Payment.all_objects.filter(pk=fake.pk).update(recorded_by=None, receipt_year=None)
        real = Payment.objects.create(member=self.a, year=2026, installments=1, date=_dt.date(2026, 10, 25), recorded_by=u)
        mig.forward(apps, None)
        fake.refresh_from_db(); real.refresh_from_db()
        self.assertIsNone(fake.date)
        self.assertEqual(fake.receipt_no, f"R-2025-{fake.pk:05d}")
        self.assertEqual(real.date, _dt.date(2026, 10, 25))  # a recorded payment keeps its date

    def test_monthly_stats_use_real_payment_dates(self):
        from . import monthly
        Payment.objects.create(member=self.a, year=self.Y, installments=1, date=_dt.date(2031, 2, 10))
        Payment.objects.create(member=self.b, year=self.Y, installments=1, date=_dt.date(2031, 3, 5))
        Payment.objects.create(member=self.b, year=self.Y, installments=1, date=None)  # unknown date
        st = monthly.year_stats(self.Y, today=_dt.date(2031, 6, 15))
        rows = {r["month"]: r for r in st["rows"]}
        self.assertEqual(len(rows), 6)  # January -> June
        self.assertEqual(rows[2]["amount"], 2000)
        self.assertEqual(rows[3]["amount"], 4000)
        self.assertEqual(rows[1]["amount"] + rows[4]["amount"] + rows[6]["amount"], 0)
        # the undated payment covers b's 2nd period (May-August): estimated in May, apart from the real
        self.assertEqual((st["total"], st["total_real"], st["total_est"]), (10000, 6000, 4000))
        self.assertEqual((rows[5]["real"], rows[5]["estimated"]), (0, 4000))
        self.assertEqual((st["undated_n"], st["undated_sum"]), (1, 4000))
        self.assertEqual((rows[3]["change"], rows[3]["pct"]), (2000, 100))
        self.assertEqual((rows[2]["payers"], rows[2]["n_payments"]), (1, 1))
        # deadline of the 1st installment is 30 April: nobody late before
        self.assertEqual(rows[3]["late"], 0)
        others = Member.objects.filter(active=True).count() - 2
        self.assertEqual(rows[4]["late"], others)  # a and b paid the 1st before 30 April
        self.assertEqual(rows[5]["ok"], 2)
        # cumulated: due from the start of each period, received by real date
        self.assertEqual(rows[1]["cum_paid"], 0)
        self.assertEqual(rows[3]["cum_paid"], 6000)

    def test_unknown_date_makes_status_unknown_not_paid(self):
        from . import monthly
        Payment.objects.create(member=self.a, year=self.Y, installments=1, date=None)
        st = monthly.year_stats(self.Y, today=_dt.date(2031, 5, 10))
        may = st["rows"][4]
        self.assertEqual(may["ok_est"], 1)  # a: on time only according to the estimated month
        self.assertEqual(may["unknown"], 0)
        self.assertGreaterEqual(may["late"], 1)  # b: nothing paid -> never counted as paid

    def test_payment_form_requires_real_date_and_keeps_it(self):
        from .forms import PaymentEditForm, PaymentForm
        f = PaymentForm(data={"member": self.a.pk, "year": self.Y, "installments": 1, "date": ""})
        self.assertFalse(f.is_valid())
        tomorrow = timezone.localdate() + _dt.timedelta(days=1)
        f = PaymentForm(data={"member": self.a.pk, "year": self.Y, "installments": 1, "date": tomorrow.isoformat()})
        self.assertIn("date", f.errors)
        p = Payment.objects.create(member=self.a, year=self.Y, installments=1, date=_dt.date(2026, 3, 1))
        self.assertIsNotNone(p.recorded_at)
        f = PaymentEditForm(data={"member": self.a.pk, "year": self.Y, "installments": 1, "amount": p.amount,
                                  "date": "2026-04-01"}, instance=p)
        self.assertTrue(f.is_valid(), f.errors)
        self.assertEqual(f.save().date, _dt.date(2026, 3, 1))  # a recorded date is never changed
        q = Payment.objects.create(member=self.a, year=self.Y, installments=1, date=None)
        f = PaymentEditForm(data={"member": self.a.pk, "year": self.Y, "installments": 1, "amount": q.amount,
                                  "date": "2026-02-02"}, instance=q)
        self.assertTrue(f.is_valid(), f.errors)
        self.assertEqual(f.save().date, _dt.date(2026, 2, 2))  # an unknown date can be filled once verified

    def test_monthly_page_receipt_and_exports(self):
        self.client.force_login(User.objects.get(username="finance"))
        year = timezone.localdate().year
        r = self.client.get(reverse("finance_monthly"), {"year": year})
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn("بتاريخ تقديري", html)
        self.assertIn("حالة الأعضاء في نهاية كل شهر", html)
        r = self.client.get(reverse("manage", args=["payments"]), {"nodate": "1"})
        self.assertTrue(all(o["cells"] for o in r.context["rows"]))
        self.assertIn("تقديري:", r.content.decode())
        p = Payment.objects.filter(date__isnull=True).first()
        self.assertEqual(self.client.get(reverse("receipt", args=[p.pk])).status_code, 200)
        csv_text = self.client.get(reverse("export_csv", args=["payments"]), {"year": p.year}).content.decode("utf-8")
        self.assertIn("تاريخ الدفع الفعلي", csv_text)
        self.assertIn("غير محدد", csv_text)
        self.client.force_login(User.objects.get(username="member"))
        self.assertEqual(self.client.get(reverse("finance_monthly")).status_code, 403)
        self.assertEqual(self.client.get(reverse("my_space")).status_code, 200)


class LedgerDonationDatesTests(TestCase):
    """Donations and ledger lines: financial year kept apart from the real date, never invented."""

    @classmethod
    def setUpTestData(cls):
        call_command("seed", "--reset", "--no-file", stdout=io.StringIO())

    def test_imported_lines_have_year_but_no_date(self):
        from .models import LedgerEntry
        for M in (Donation, LedgerEntry):
            self.assertFalse(M.objects.filter(date__isnull=False).exists(), M)
            self.assertFalse(M.objects.filter(year__isnull=True).exists(), M)
        self.assertTrue(Donation.objects.filter(year=2025).exists())
        self.assertTrue(LedgerEntry.objects.filter(year=2026).exists())

    def test_year_from_date_and_yearly_totals(self):
        from .models import LedgerEntry
        e = LedgerEntry.objects.create(kind="out", label="سقاية", amount=5000, date=_dt.date(2026, 3, 4))
        self.assertEqual(e.year, 2026)
        n = LedgerEntry.objects.create(kind="out", label="بلا تاريخ", amount=7000, year=2025, date=None)
        self.assertEqual(n.year, 2025)
        self.client.force_login(User.objects.get(username="finance"))
        r = self.client.get(reverse("manage", args=["ledger"]), {"y": "2025", "nodate": "1", "q": "بلا تاريخ"})
        self.assertIn(n.pk, [row["id"] for row in r.context["rows"]])
        self.assertNotIn(e.pk, [row["id"] for row in r.context["rows"]])
        r = self.client.get(reverse("manage", args=["ledger"]), {"nodate": "0"})
        self.assertEqual([row["id"] for row in r.context["rows"]], [e.pk])
        self.assertEqual(self.client.get(reverse("annual_report", args=[2025])).status_code, 200)
        self.assertEqual(self.client.get(reverse("finance"), {"y": 2026}).status_code, 200)
        self.assertEqual(self.client.get(reverse("stats")).status_code, 403 if not
                         _roles.has_role(User.objects.get(username="finance"), _roles.ADMIN) else 200)
        csv_text = self.client.get(reverse("export_csv", args=["ledger"])).content.decode("utf-8")
        self.assertIn("السنة المالية", csv_text)
        self.assertIn("غير محدد", csv_text)

    def test_forms_require_real_date_and_keep_it(self):
        from .forms import DonationForm, LedgerForm
        from .models import LedgerEntry
        data = {"kind": "out", "label": "مصروف", "amount": 100, "year": "", "date": ""}
        self.assertIn("date", LedgerForm(data=data).errors)
        data["date"] = (timezone.localdate() + _dt.timedelta(days=2)).isoformat()
        self.assertIn("date", LedgerForm(data=data).errors)
        data["date"] = "2026-05-05"
        f = LedgerForm(data=data)
        self.assertTrue(f.is_valid(), f.errors)
        e = f.save()
        self.assertEqual(e.year, 2026)
        f = LedgerForm(data={**data, "date": "2026-06-06"}, instance=e)
        self.assertTrue(f.is_valid(), f.errors)
        self.assertEqual(f.save().date, _dt.date(2026, 5, 5))  # never changed
        d = Donation.objects.filter(date__isnull=True).first()
        base = {"donor_name": d.donor_name, "amount": d.amount, "campaign": d.campaign, "year": d.year}
        f = DonationForm(data={**base, "date": ""}, instance=d)
        self.assertTrue(f.is_valid(), f.errors)  # an old entry may stay without date
        self.assertIsNone(f.save().date)
        f = DonationForm(data={**base, "date": "2026-02-01"}, instance=d)
        self.assertTrue(f.is_valid(), f.errors)
        self.assertEqual(f.save().date, _dt.date(2026, 2, 1))  # filled once verified
        self.assertEqual(LedgerEntry.objects.filter(pk=e.pk).count(), 1)



class EstimatedMonthsTests(TestCase):
    """Undated paid installments: placed in the first month of their period, always marked estimated."""

    @classmethod
    def setUpTestData(cls):
        call_command("seed", "--reset", "--no-file", stdout=io.StringIO())

    def setUp(self):
        from .models import PaymentAllocation
        self.A = PaymentAllocation
        self.m = Member.objects.create(name="عضو تجربة", category=500, joined=_dt.date(2024, 1, 1))

    def shares(self, p):
        return [(a.period, a.units, a.amount, a.month) for a in self.A.objects.filter(payment=p).order_by("period")]

    def test_full_year_split_over_three_periods(self):
        p = Payment.objects.create(member=self.m, year=2024, installments=3, amount=6000, date=None)
        self.assertEqual(self.shares(p), [(1, 1, 2000, _dt.date(2024, 1, 1)), (2, 1, 2000, _dt.date(2024, 5, 1)),
                                          (3, 1, 2000, _dt.date(2024, 9, 1))])
        self.assertEqual(p.date_label, "تقديري: يناير، مايو، سبتمبر 2024")
        self.assertIsNone(Payment.objects.get(pk=p.pk).date)  # the real date stays empty

    def test_follows_earlier_payments_and_half_installments(self):
        Payment.objects.create(member=self.m, year=2024, installments=1, date=_dt.date(2024, 2, 1))
        p = Payment.objects.create(member=self.m, year=2024, installments=_D("1.5"), amount=3000, date=None)
        self.assertEqual(self.shares(p), [(2, 1, 2000, _dt.date(2024, 5, 1)), (3, _D("0.5"), 1000, _dt.date(2024, 9, 1))])

    def test_real_date_replaces_estimate_and_cancel_removes_it(self):
        p = Payment.objects.create(member=self.m, year=2024, installments=2, amount=4000, date=None)
        self.assertEqual(len(self.shares(p)), 2)
        p.date = _dt.date(2024, 3, 3)
        p.save()
        self.assertEqual(self.shares(p), [])
        q = Payment.objects.create(member=self.m, year=2024, installments=1, amount=2000, date=None)
        self.assertEqual(self.shares(q)[0][0], 3)  # after the 2 real installments
        q.cancel(User.objects.get(username="finance"), "خطأ")
        self.assertEqual(self.shares(q), [])

    def test_imported_payments_all_estimated_and_totals_kept(self):
        from django.db.models import Sum
        undated = Payment.objects.filter(date__isnull=True)
        self.assertTrue(undated.exists())
        self.assertFalse(undated.exclude(pk__in=self.A.objects.values("payment")).exists())
        self.assertEqual(self.A.objects.aggregate(s=Sum("amount"))["s"], undated.aggregate(s=Sum("amount"))["s"])
        self.assertTrue(all(a.estimated for a in self.A.objects.all()))
        self.assertTrue(all(a.month.day == 1 and a.month.month in (1, 5, 9) for a in self.A.objects.all()))

    def test_schedule_change_moves_estimates(self):
        plan = subs.create_plan(2024)
        p = Payment.objects.create(member=self.m, year=2024, installments=1, amount=2000, date=None)
        inst = plan.installments.order_by("number").first()
        inst.start_date = _dt.date(2024, 2, 10)
        inst.save()
        self.assertEqual(self.shares(p)[0][3], _dt.date(2024, 2, 1))

    def test_pages_show_estimated(self):
        self.client.force_login(User.objects.get(username="member"))
        self.assertEqual(self.client.get(reverse("finance")).status_code, 200)
        self.assertEqual(self.client.get(reverse("my_space")).status_code, 200)
        self.client.force_login(User.objects.get(username="finance"))
        p = Payment.objects.filter(date__isnull=True).first()
        self.assertEqual(self.client.get(reverse("receipt", args=[p.pk])).status_code, 200)
        csv_text = self.client.get(reverse("export_csv", args=["payments"]), {"year": p.year}).content.decode("utf-8")
        self.assertIn("الشهر التقديري", csv_text)


class AssignDatesTests(TestCase):
    """Old undated paid subscriptions and donations get a date on 15/01, 15/05 or 15/09."""

    @classmethod
    def setUpTestData(cls):
        call_command("seed", "--reset", "--no-file", stdout=io.StringIO())

    def totals(self):
        from django.db.models import Sum
        return sorted(Payment.objects.values_list("member_id", "year").annotate(a=Sum("amount"), u=Sum("installments"))
                      .values_list("member_id", "year", "a", "u"))

    def test_dry_run_changes_nothing(self):
        n = Payment.objects.filter(date__isnull=True).count()
        call_command("assign_dates", stdout=io.StringIO())
        self.assertEqual(Payment.objects.filter(date__isnull=True).count(), n)

    def test_apply_splits_per_period_and_keeps_totals(self):
        from django.db.models import Sum
        u = User.objects.get(username="finance")
        m = Member.objects.create(name="عضو مؤرخ", category=500, joined=_dt.date(2025, 1, 1))
        real = Payment.objects.create(member=m, year=2025, installments=1, amount=2000, date=_dt.date(2025, 2, 3), recorded_by=u)
        old = Payment.objects.create(member=m, year=2025, installments=2, amount=4000, date=None, note="من تقرير 2025")
        cancelled = Payment.objects.create(member=m, year=2025, installments=1, amount=2000, date=None)
        cancelled.cancel(u, "خطأ")
        receipt = old.receipt_no
        before, don_before = self.totals(), Donation.objects.aggregate(s=Sum("amount"))["s"]
        n_don = Donation.objects.filter(date__isnull=True).count()
        call_command("assign_dates", "--apply", stdout=io.StringIO())
        self.assertEqual(self.totals(), before)
        self.assertEqual(Donation.objects.aggregate(s=Sum("amount"))["s"], don_before)
        self.assertFalse(Payment.objects.filter(date__isnull=True).exists())
        self.assertFalse(Donation.objects.filter(date__isnull=True).exists())
        real.refresh_from_db(); old.refresh_from_db(); cancelled.refresh_from_db()
        self.assertEqual((real.date, real.date_assigned), (_dt.date(2025, 2, 3), False))  # untouched
        self.assertIsNone(cancelled.date)  # cancelled: left as it is
        # m's 1st period was paid on a real date: the old payment covers periods 2 and 3
        self.assertEqual((old.date, old.installments, old.amount, old.receipt_no), (_dt.date(2025, 5, 15), 1, 2000, receipt))
        part = Payment.objects.get(member=m, date=_dt.date(2025, 9, 15))
        self.assertEqual((part.installments, part.amount, part.date_assigned), (1, 2000, True))
        dates = set(Payment.objects.filter(date_assigned=True).values_list("date", flat=True))
        self.assertTrue(all(d.day == 15 and d.month in (1, 5, 9) for d in dates))
        don_dates = Donation.objects.filter(date_assigned=True).values_list("date", flat=True)
        self.assertEqual(len(don_dates), n_don)
        self.assertTrue(all(d.day == 15 and d.month in (1, 5, 9) for d in don_dates))
        self.assertFalse(PaymentAllocation_exists())
        # monthly figures now come from these dates
        from . import monthly
        st = monthly.year_stats(2025, today=_dt.date(2026, 1, 1))
        self.assertEqual(st["total_est"], 0)
        self.assertGreater(st["rows"][4]["real"], 0)  # May
        self.assertTrue(AuditLog.objects.filter(action="تأريخ السجلات القديمة").exists())


def PaymentAllocation_exists():
    from .models import PaymentAllocation
    return PaymentAllocation.objects.exists()


class SpreadDatesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed", "--reset", "--no-file", stdout=io.StringIO())

    def test_spread_within_periods_and_twelve_months(self):
        from django.db.models import Sum
        m = Member.objects.create(name="عضو حقيقي", category=500, joined=_dt.date(2025, 1, 1))
        real = Payment.objects.create(member=m, year=2025, installments=1, amount=2000, date=_dt.date(2025, 5, 2))
        call_command("assign_dates", "--apply", stdout=io.StringIO())
        before = (Payment.objects.aggregate(s=Sum("amount"))["s"], Donation.objects.aggregate(s=Sum("amount"))["s"])
        from .models import LedgerEntry
        ledger_before = sorted(LedgerEntry.objects.values_list("year", "kind").annotate(s=Sum("amount")))
        period_of = {}
        for p in Payment.objects.filter(date_assigned=True):
            period_of[p.pk] = (p.date.month - 1) // 4
        call_command("spread_dates", "--apply", stdout=io.StringIO())
        self.assertEqual(before, (Payment.objects.aggregate(s=Sum("amount"))["s"], Donation.objects.aggregate(s=Sum("amount"))["s"]))
        self.assertEqual(ledger_before, sorted(LedgerEntry.objects.values_list("year", "kind").annotate(s=Sum("amount"))))
        real.refresh_from_db()
        self.assertEqual(real.date, _dt.date(2025, 5, 2))  # a recorded date never moves
        months = set()
        for p in Payment.objects.filter(date_assigned=True):
            self.assertEqual((p.date.month - 1) // 4, period_of[p.pk])  # still in its own 4-month period
            self.assertEqual(p.date.day, 15)
            if p.year == 2025:
                months.add(p.date.month)
        self.assertEqual(months, set(range(1, 13)))  # all 12 months used
        don = {d.date.month for d in Donation.objects.filter(date_assigned=True, year=2025)}
        self.assertGreater(len(don), 9)
        self.assertTrue(all(d.date <= timezone.localdate() for d in Donation.objects.filter(date_assigned=True)))
        from .models import LedgerEntry
        out = LedgerEntry.objects.filter(kind="out")
        self.assertFalse(out.filter(date__isnull=True).exists())  # every expense has a date now
        self.assertTrue(all(e.date.year == e.year and e.date.day == 15 for e in out))
        self.assertTrue(LedgerEntry.objects.filter(kind="in", date__isnull=True).exists())  # income lines untouched
