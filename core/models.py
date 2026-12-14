import math
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import Sum
from django.utils import timezone

INSTALLMENTS_PER_YEAR = 3   # one installment covers 4 months
MONTHS_PER_INSTALLMENT = 4


class Member(models.Model):
    CATEGORY_CHOICES = [(500, "500 أوقية / شهر"), (1000, "1000 أوقية / شهر")]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True,
                                on_delete=models.SET_NULL, related_name="member",
                                verbose_name="حساب الدخول")
    name = models.CharField("الاسم", max_length=150)
    phone = models.CharField("الهاتف", max_length=30, blank=True)
    category = models.PositiveIntegerField("الفئة", choices=CATEGORY_CHOICES, default=1000)
    active = models.BooleanField("نشط", default=True)
    joined = models.DateField("تاريخ الانضمام", default=timezone.localdate)

    class Meta:
        verbose_name = "عضو"
        verbose_name_plural = "الأعضاء"
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def installment_amount(self):
        return self.category * MONTHS_PER_INSTALLMENT

    def year_due(self, year):
        """Amount due for the year so far (full year for past years)."""
        today = timezone.localdate()
        if year < today.year:
            n = INSTALLMENTS_PER_YEAR
        elif year > today.year:
            n = 0
        else:
            n = math.ceil(today.month / MONTHS_PER_INSTALLMENT)
        return n * self.installment_amount

    def year_paid(self, year):
        return self.payments.filter(year=year).aggregate(s=Sum("amount"))["s"] or 0

    def year_installments(self, year):
        return self.payments.filter(year=year).aggregate(s=Sum("installments"))["s"] or Decimal(0)

    def year_arrears(self, year):
        return max(self.year_due(year) - self.year_paid(year), 0)


class Payment(models.Model):
    member = models.ForeignKey(Member, on_delete=models.CASCADE, related_name="payments", verbose_name="العضو")
    year = models.PositiveIntegerField("السنة", default=timezone.localdate().year)
    installments = models.DecimalField("عدد الدفعات", max_digits=3, decimal_places=1, default=1,
                                       help_text="كل دفعة = 4 أشهر من الاشتراك")
    amount = models.PositiveIntegerField("المبلغ (أوقية قديمة)", blank=True,
                                         help_text="يُحسب تلقائياً إذا تُرك فارغاً")
    date = models.DateField("تاريخ الدفع", default=timezone.localdate)
    note = models.CharField("ملاحظة", max_length=200, blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.SET_NULL, editable=False, verbose_name="سجّلها")

    class Meta:
        verbose_name = "دفعة اشتراك"
        verbose_name_plural = "دفعات الاشتراكات"
        ordering = ["-date", "-id"]

    def save(self, *args, **kwargs):
        if not self.amount:
            self.amount = int(self.installments * self.member.installment_amount)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.member} — {self.year} — {self.amount}"


class Donation(models.Model):
    donor_name = models.CharField("اسم المتبرع", max_length=150)
    member = models.ForeignKey(Member, null=True, blank=True, on_delete=models.SET_NULL,
                               related_name="donations", verbose_name="العضو (إن وُجد)")
    amount = models.PositiveIntegerField("المبلغ (أوقية قديمة)")
    campaign = models.CharField("الحملة", max_length=150, default="نشاطات المكتب الموسمية")
    date = models.DateField("التاريخ", default=timezone.localdate)

    class Meta:
        verbose_name = "تبرع"
        verbose_name_plural = "التبرعات"
        ordering = ["-date", "-amount"]

    def __str__(self):
        return f"{self.donor_name} — {self.amount}"


class LedgerEntry(models.Model):
    """Income/expense line of the office's official accounts (what the public summary shows)."""
    INCOME, EXPENSE = "in", "out"
    KIND_CHOICES = [(INCOME, "مدخول"), (EXPENSE, "مصروف")]

    kind = models.CharField("النوع", max_length=3, choices=KIND_CHOICES)
    label = models.CharField("البند", max_length=200)
    amount = models.PositiveIntegerField("المبلغ (أوقية قديمة)")
    date = models.DateField("التاريخ", default=timezone.localdate)
    note = models.TextField("تفاصيل", blank=True)

    class Meta:
        verbose_name = "قيد مالي"
        verbose_name_plural = "المداخيل والمصاريف"
        ordering = ["-date", "-amount"]

    def __str__(self):
        return f"{self.get_kind_display()}: {self.label} ({self.amount})"


class Achievement(models.Model):
    YEAR_CHOICES = [("2025", "2025"), ("2026", "2026"), ("both", "2025 و 2026")]
    year = models.CharField("السنة", max_length=10, choices=YEAR_CHOICES)
    text = models.TextField("النص بالعربية")
    text_fr = models.TextField("النص بالفرنسية", blank=True)
    order = models.PositiveIntegerField("الترتيب", default=0)

    class Meta:
        verbose_name = "إنجاز"
        verbose_name_plural = "المنجزات"
        ordering = ["order", "id"]

    def __str__(self):
        return self.text[:60]


class News(models.Model):
    title = models.CharField("العنوان", max_length=200)
    body = models.TextField("النص")
    is_public = models.BooleanField("علني", default=True,
                                    help_text="غير مؤشَّر = إعلان داخلي يراه الأعضاء فقط")
    published = models.BooleanField("منشور", default=True)
    created = models.DateTimeField("تاريخ النشر", default=timezone.now)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                               on_delete=models.SET_NULL, editable=False, verbose_name="الكاتب")

    class Meta:
        verbose_name = "خبر / إعلان"
        verbose_name_plural = "الأخبار والإعلانات"
        ordering = ["-created"]

    def __str__(self):
        return self.title


class Message(models.Model):
    JOIN, CONTACT = "join", "contact"
    KIND_CHOICES = [(JOIN, "طلب انضمام"), (CONTACT, "رسالة")]
    kind = models.CharField("النوع", max_length=10, choices=KIND_CHOICES, default=CONTACT)
    name = models.CharField("الاسم", max_length=150)
    phone = models.CharField("الهاتف", max_length=30, blank=True)
    body = models.TextField("الرسالة")
    created = models.DateTimeField("التاريخ", auto_now_add=True)
    handled = models.BooleanField("تمت المعالجة", default=False)

    class Meta:
        verbose_name = "رسالة / طلب انضمام"
        verbose_name_plural = "الرسائل وطلبات الانضمام"
        ordering = ["handled", "-created"]

    def __str__(self):
        return f"{self.get_kind_display()} — {self.name}"
