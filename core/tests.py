import io

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from .models import Member, Payment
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
        for name in ("home", "about", "achievements", "news", "contact", "login"):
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
        html = self.client.get(reverse("finance")).content.decode()
        income, expense = sum(a for _, a in INCOME), sum(a for _, a in EXPENSE)
        for total in (sp(income), sp(expense), sp(income - expense)):
            self.assertIn(total, html)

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

    def test_contact_creates_message(self):
        r = self.client.post(reverse("contact"), {"name": "تجربة", "phone": "", "body": "أريد الانضمام"})
        self.assertEqual(r.status_code, 302)
        for page in ("contact", "home", "about", "login"):
            self.assertNotContains(self.client.get(reverse(page)), "type=join")
        self.assertNotContains(self.client.get(reverse("contact")), "الانضمام")
        self.login("admin")
        self.assertIn("أريد الانضمام", self.client.get(reverse("inbox")).content.decode())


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
        self.assertContains(r, "اسم المستخدم مستعمل")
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
