import math
import re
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
        """Amount due for the year so far (full year for past years).

        With a payment schedule for the year (SubscriptionYear), an installment is due
        once its start date has come; otherwise the historical rule applies
        (3 installments of 4 months, due when their period starts)."""
        today = timezone.localdate()
        plan = SubscriptionYear.objects.filter(year=year).first()
        if plan is not None:
            return sum(i.amount_for(self) for i in plan.installments.all() if i.start_date <= today)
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


class ActivePaymentManager(models.Manager):
    """Default manager: cancelled payments are kept in the database but never counted."""
    def get_queryset(self):
        return super().get_queryset().filter(cancelled=False)


class Payment(models.Model):
    member = models.ForeignKey(Member, on_delete=models.CASCADE, related_name="payments", verbose_name="العضو")
    year = models.PositiveIntegerField("السنة", default=timezone.localdate().year)
    installments = models.DecimalField("عدد الدفعات", max_digits=3, decimal_places=1, default=1,
                                       help_text="كل دفعة = 4 أشهر من الاشتراك")
    amount = models.PositiveIntegerField("المبلغ (أوقية قديمة)", blank=True,
                                         help_text="يُحسب تلقائياً إذا تُرك فارغاً")
    # the day the member actually paid: never invented. Empty (None) = not known yet (old records
    # imported from the yearly reports, which give totals per member but no dates), until verified.
    # It is NOT the due date: that is the period of each installment (Installment.start_date/end_date).
    date = models.DateField("تاريخ الدفع", default=timezone.localdate, null=True, blank=True)
    # when the payment was entered in the platform (automatic; empty for the imported records)
    recorded_at = models.DateTimeField("تاريخ التسجيل في المنصة", null=True, blank=True, editable=False)
    # year shown in the receipt number, fixed once the receipt exists (R-<year>-<id>)
    receipt_year = models.PositiveIntegerField("سنة الإيصال", null=True, blank=True, editable=False)
    # the date was CHOSEN (15th of the first month of the period) for an old record that had none,
    # at the bureau's request, so that statistics are spread over the year (kept for the record)
    date_assigned = models.BooleanField("تاريخ مختار (سجل قديم دون تاريخ)", default=False, editable=False)
    note = models.CharField("ملاحظة", max_length=200, blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.SET_NULL, editable=False, verbose_name="المسجل")
    # a financial record is never deleted: a wrong entry is cancelled, with its reason
    cancelled = models.BooleanField("ملغاة", default=False, editable=False)
    cancel_reason = models.CharField("سبب الإلغاء", max_length=200, blank=True, editable=False)
    cancelled_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                     editable=False, related_name="+", verbose_name="ألغاها المستخدم")
    cancelled_at = models.DateTimeField("تاريخ الإلغاء", null=True, blank=True, editable=False)

    objects = ActivePaymentManager()
    all_objects = models.Manager()

    class Meta:
        base_manager_name = "all_objects"
        verbose_name = "دفعة اشتراك"
        verbose_name_plural = "دفعات الاشتراكات"
        ordering = [models.F("date").desc(nulls_last=True), "-id"]

    def save(self, *args, **kwargs):
        if self._state.adding:
            self.recorded_at = self.recorded_at or timezone.now()
            self.receipt_year = self.receipt_year or (self.date.year if self.date else self.year)
        if not self.amount:
            plan = SubscriptionYear.objects.filter(year=self.year).first()
            if plan is not None and plan.installments.exists():
                before = self.member.payments.filter(year=self.year).exclude(pk=self.pk)
                done = before.aggregate(s=Sum("installments"))["s"] or Decimal(0)
                self.amount = plan.amount_for_units(self.member, done, Decimal(self.installments))
            else:
                self.amount = int(self.installments * self.member.installment_amount)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.member} — {self.year} — {self.amount}"

    @property
    def receipt_no(self):
        return f"R-{self.receipt_year or self.year}-{self.pk:05d}"

    @property
    def date_known(self):
        return self.date is not None

    @property
    def date_label(self):
        """Real date, or the estimated month(s) clearly marked as such."""
        if self.date:
            return self.date.strftime("%d/%m/%Y")
        est = self.estimated_label
        return f"تقديري: {est}" if est else "غير محدد"

    @property
    def estimated_label(self):
        """Estimated month(s) of a payment without a real date, e.g. «يناير، مايو 2026»."""
        if self.date or not self.pk:
            return ""
        months = sorted({a.month for a in self.allocations.all()})
        if not months:
            return ""
        years = {m.year for m in months}
        names = "، ".join(MONTHS_AR[m.month - 1] + ("" if len(years) == 1 else f" {m.year}") for m in months)
        return f"{names} {months[0].year}" if len(years) == 1 else names

    def cancel(self, user, reason):
        self.cancelled, self.cancel_reason = True, reason[:200]
        self.cancelled_by, self.cancelled_at = user, timezone.now()
        self.save(update_fields=["cancelled", "cancel_reason", "cancelled_by", "cancelled_at"])


MONTHS_AR = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]


class PaymentAllocation(models.Model):
    """ESTIMATED month of a paid installment whose real payment date is not known.

    Old records (imported from the yearly reports) have no payment date. So that the monthly
    statistics are spread over the year instead of piled in one month, each such payment is split
    over the subscription periods it covers (the year has 3 periods of 4 months), and each share is
    placed in the first month of its period. These rows are always estimates: the payment's own
    date stays empty, real dates are never touched, and a payment that was not made gets nothing.
    They are rebuilt automatically from the payments (subscriptions.rebuild_allocations)."""
    payment = models.ForeignKey(Payment, on_delete=models.CASCADE, related_name="allocations", verbose_name="الدفعة")
    year = models.PositiveIntegerField("سنة الاشتراك")
    period = models.PositiveSmallIntegerField("فترة الاشتراك")
    units = models.DecimalField("الجزء من الفترة", max_digits=3, decimal_places=1)
    amount = models.PositiveIntegerField("المبلغ المنسوب (أوقية قديمة)")
    month = models.DateField("الشهر المعتمد (تقديري)", help_text="أول يوم من الشهر")
    estimated = models.BooleanField("تقديري", default=True, editable=False)

    class Meta:
        verbose_name = "توزيع تقديري لدفعة"
        verbose_name_plural = "التوزيع التقديري للدفعات غير المؤرخة"
        ordering = ["month", "payment_id"]

    def __str__(self):
        return f"{self.payment} — الفترة {self.period} — {self.month:%m/%Y} (تقديري)"


class Donation(models.Model):
    donor_name = models.CharField("اسم المتبرع", max_length=150)
    member = models.ForeignKey(Member, null=True, blank=True, on_delete=models.SET_NULL,
                               related_name="donations", verbose_name="العضو (إن وجد)")
    amount = models.PositiveIntegerField("المبلغ (أوقية قديمة)")
    campaign = models.CharField("الحملة", max_length=150, default="نشاطات المكتب الموسمية")
    # financial year the entry belongs to (yearly report, totals). Kept apart from the date,
    # which is the real day of the operation and stays empty (None) when it is not known.
    year = models.PositiveIntegerField("السنة المالية", null=True, blank=True,
                                       help_text="تُملأ تلقائياً من التاريخ إذا تُركت فارغة")
    date = models.DateField("التاريخ الفعلي", default=timezone.localdate, null=True, blank=True)
    date_assigned = models.BooleanField("تاريخ مختار (سجل قديم دون تاريخ)", default=False, editable=False)

    class Meta:
        verbose_name = "تبرع"
        verbose_name_plural = "التبرعات"
        ordering = ["-year", models.F("date").desc(nulls_last=True), "-amount"]

    def save(self, *args, **kwargs):
        if not self.year:
            self.year = self.date.year if self.date else timezone.localdate().year
        super().save(*args, **kwargs)

    @property
    def date_label(self):
        return self.date.strftime("%d/%m/%Y") if self.date else "غير محدد"

    def __str__(self):
        return f"{self.donor_name} — {self.amount}"


class LedgerEntry(models.Model):
    """Income/expense line of the office's official accounts (what the public summary shows)."""
    INCOME, EXPENSE = "in", "out"
    KIND_CHOICES = [(INCOME, "إيراد"), (EXPENSE, "نفقة")]

    kind = models.CharField("النوع", max_length=3, choices=KIND_CHOICES)
    label = models.CharField("البند", max_length=200)
    amount = models.PositiveIntegerField("المبلغ (أوقية قديمة)")
    # financial year the entry belongs to (yearly report, totals). Kept apart from the date,
    # which is the real day of the operation and stays empty (None) when it is not known.
    year = models.PositiveIntegerField("السنة المالية", null=True, blank=True,
                                       help_text="تُملأ تلقائياً من التاريخ إذا تُركت فارغة")
    date = models.DateField("التاريخ الفعلي", default=timezone.localdate, null=True, blank=True)
    date_assigned = models.BooleanField("تاريخ مختار (سجل قديم دون تاريخ)", default=False, editable=False)
    note = models.TextField("تفاصيل", blank=True)
    carryover = models.BooleanField(
        "رصيد مرحّل من السنة السابقة", default=False,
        help_text="إيراد يمثل المتبقي من ميزانية السنة السابقة: يُحسب في سنته فقط، ولا يدخل في مجموع كل السنوات حتى لا يُحسب مرتين.")

    class Meta:
        verbose_name = "قيد مالي"
        verbose_name_plural = "الإيرادات والنفقات"
        ordering = ["-year", models.F("date").desc(nulls_last=True), "-amount"]

    def save(self, *args, **kwargs):
        if not self.year:
            self.year = self.date.year if self.date else timezone.localdate().year
        super().save(*args, **kwargs)

    @property
    def date_label(self):
        return self.date.strftime("%d/%m/%Y") if self.date else "غير محدد"

    def __str__(self):
        return f"{self.get_kind_display()}: {self.label} ({self.amount})"


def achievement_years():
    """From 2025 to the current year, newest first: a new year appears by itself on 1 January."""
    return [str(y) for y in range(max(timezone.localdate().year, 2026), 2024, -1)]


def achievement_year_choices():
    return [(y, y) for y in achievement_years()] + [("both", "2025 و2026")]


def guess_achievement_category(text):
    """Best guess of an achievement's type from its wording (used when the media officer leaves it empty)."""
    t = text or ""
    rules = [("health", r"صحي|طب|علاج|عيون"), ("charity", r"خيري|سلال|أضاحي|توزيع|تضامن|كسوة"),
             ("education", r"تكريم|متفوق|مسابق|سقاية|تعليم|مدرس|دراس"),
             ("finance", r"موارد|اشتراك|تبرع|تمويل"), ("participation", r"مشارك|مؤتمر|مهرجان|اجتماع|ملتقى|تمثيل")]
    for key, pattern in rules:
        if re.search(pattern, t):
            return key
    return "other"


class Achievement(models.Model):
    CATEGORIES = [("education", "تعليم وتكريم"), ("health", "صحة"), ("charity", "عمل خيري"),
                  ("participation", "مشاركات وتمثيل"), ("finance", "موارد وتمويل"), ("other", "أخرى")]
    year = models.CharField("السنة", max_length=10, choices=achievement_year_choices)
    category = models.CharField("النوع", max_length=20, choices=CATEGORIES, blank=True,
                                help_text="يحدد الأيقونة واللون في صفحة الإنجازات. إذا تُرك فارغاً، يُختار تلقائياً من النص.")
    text = models.TextField("النص بالعربية")
    text_fr = models.TextField("النص بالفرنسية", blank=True)
    order = models.PositiveIntegerField("الترتيب", default=0)
    image = models.ImageField("صورة", upload_to="achievements/", blank=True,
                              help_text="اختيارية، ويُصغَّر حجمها تلقائياً عند الحفظ.")

    class Meta:
        verbose_name = "إنجاز"
        verbose_name_plural = "الإنجازات"
        ordering = ["order", "id"]

    def __str__(self):
        return self.text[:60]

    def save(self, *args, **kwargs):
        if not self.category:
            self.category = guess_achievement_category(self.text)
        super().save(*args, **kwargs)


class News(models.Model):
    title = models.CharField("العنوان", max_length=200)
    body = models.TextField("النص")
    is_public = models.BooleanField("علني", default=True,
                                    help_text="إذا لم يُحدَّد هذا الخيار، يكون إعلاناً داخلياً لا يطلع عليه إلا الأعضاء.")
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
    JOIN, CONTACT, RESET = "join", "contact", "reset"
    KIND_CHOICES = [(JOIN, "طلب انضمام"), (CONTACT, "رسالة"), (RESET, "طلب كلمة مرور جديدة")]
    kind = models.CharField("النوع", max_length=10, choices=KIND_CHOICES, default=CONTACT)
    name = models.CharField("الاسم", max_length=150)
    phone = models.CharField("الهاتف", max_length=30, blank=True)
    body = models.TextField("الرسالة")
    created = models.DateTimeField("التاريخ", auto_now_add=True)
    handled = models.BooleanField("تمت المعالجة", default=False)

    class Meta:
        verbose_name = "رسالة"
        verbose_name_plural = "الرسائل"
        ordering = ["handled", "-created"]

    def __str__(self):
        return f"{self.get_kind_display()} — {self.name}"


# ---------------------------------------------------------------------------
# Payment schedule and automatic reminders
# ---------------------------------------------------------------------------
class SubscriptionYear(models.Model):
    """The subscription schedule of one year: its installments and reminder settings."""
    year = models.PositiveIntegerField("سنة الاشتراك", unique=True)
    auto_reminders = models.BooleanField("التذكيرات التلقائية مفعلة", default=True)

    class Meta:
        verbose_name = "جدول اشتراكات سنة"
        verbose_name_plural = "جداول الاشتراكات"
        ordering = ["-year"]

    def __str__(self):
        return f"اشتراكات {self.year}"

    def amount_for_units(self, member, done, units):
        """Price of `units` installments for `member`, starting after `done` already paid."""
        insts = list(self.installments.all())
        total, pos, end = Decimal(0), Decimal(done), Decimal(done) + Decimal(units)
        while pos < end:
            idx = int(pos)  # 0-based installment being paid
            step = min(Decimal(1) - (pos - idx), end - pos)
            inst = insts[idx] if idx < len(insts) else (insts[-1] if insts else None)
            price = inst.amount_for(member) if inst else member.installment_amount
            total += step * price
            pos += step
        return int(total)


class Installment(models.Model):
    plan = models.ForeignKey(SubscriptionYear, on_delete=models.CASCADE, related_name="installments",
                             verbose_name="السنة")
    number = models.PositiveSmallIntegerField("رقم الدفعة")
    amount_500 = models.PositiveIntegerField("قيمة الدفعة — فئة 500", default=2000)
    amount_1000 = models.PositiveIntegerField("قيمة الدفعة — فئة 1000", default=4000)
    start_date = models.DateField("بداية الدفعة")
    end_date = models.DateField("نهاية فترة السداد")
    reminder_first = models.DateField("التذكير الأول", null=True, blank=True)
    reminder_second = models.DateField("التذكير الثاني", null=True, blank=True)
    reminder_final = models.DateField("التذكير الأخير", null=True, blank=True)

    ORDINALS = {1: "الأولى", 2: "الثانية", 3: "الثالثة", 4: "الرابعة", 5: "الخامسة", 6: "السادسة",
                7: "السابعة", 8: "الثامنة", 9: "التاسعة", 10: "العاشرة", 11: "الحادية عشرة", 12: "الثانية عشرة"}

    class Meta:
        verbose_name = "دفعة مجدولة"
        verbose_name_plural = "الدفعات المجدولة"
        ordering = ["plan", "number"]
        constraints = [models.UniqueConstraint(fields=["plan", "number"], name="uniq_installment_number")]

    def __str__(self):
        return f"الدفعة {self.ordinal} — {self.plan.year}"

    @property
    def ordinal(self):
        return self.ORDINALS.get(self.number, str(self.number))

    def amount_for(self, member):
        return self.amount_500 if member.category == 500 else self.amount_1000

    def clean(self):
        from django.core.exceptions import ValidationError
        errors = {}
        if self.start_date and self.end_date and self.end_date < self.start_date:
            errors["end_date"] = "لا يمكن أن تسبق نهاية فترة السداد بدايتها."
        if self.start_date:
            for f in ("reminder_first", "reminder_second", "reminder_final"):
                d = getattr(self, f)
                if d and d < self.start_date:
                    errors[f] = "لا يمكن أن يسبق التذكير بداية فترة الدفعة."
        seq = [d for d in (self.reminder_first, self.reminder_second, self.reminder_final) if d]
        if seq != sorted(seq):
            errors.setdefault("reminder_second", "يجب أن تكون التذكيرات مرتبة: الأول، ثم الثاني، ثم الأخير.")
        if errors:
            raise ValidationError(errors)


class Reminder(models.Model):
    """One automatic reminder (internal announcement) for one installment. Created at most once."""
    FIRST, SECOND, FINAL = "first", "second", "final"
    KIND_CHOICES = [(FIRST, "التذكير الأول"), (SECOND, "التذكير الثاني"), (FINAL, "التذكير الأخير")]

    installment = models.ForeignKey(Installment, on_delete=models.PROTECT, related_name="reminders",
                                    verbose_name="الدفعة")
    kind = models.CharField("النوع", max_length=10, choices=KIND_CHOICES)
    news = models.OneToOneField(News, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="reminder", verbose_name="الإعلان")
    created = models.DateTimeField("تاريخ الإنشاء", default=timezone.now)
    recipients = models.PositiveIntegerField("عدد الأعضاء المعنيين عند الإنشاء", default=0)

    class Meta:
        verbose_name = "تذكير"
        verbose_name_plural = "سجل التذكيرات"
        ordering = ["-created"]
        constraints = [models.UniqueConstraint(fields=["installment", "kind"], name="uniq_reminder_kind")]

    def __str__(self):
        return f"{self.get_kind_display()} — {self.installment}"


# ---------------------------------------------------------------------------
# Accounts and activity log
# ---------------------------------------------------------------------------
class AccountFlag(models.Model):
    """Per-account flags: a temporary password must be changed at the first login."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="flags")
    must_change_password = models.BooleanField("يجب تغيير كلمة المرور", default=True)

    class Meta:
        verbose_name = "إعدادات حساب"
        verbose_name_plural = "إعدادات الحسابات"

    @classmethod
    def require_change(cls, user, value=True):
        cls.objects.update_or_create(user=user, defaults={"must_change_password": value})


class AuditLog(models.Model):
    """Who did what on the platform (bureau actions only; never passwords)."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             verbose_name="المستخدم")
    action = models.CharField("العملية", max_length=60)
    target = models.CharField("العنصر", max_length=200, blank=True)
    details = models.TextField("التفاصيل", blank=True)
    created = models.DateTimeField("التاريخ", default=timezone.now, db_index=True)

    class Meta:
        verbose_name = "عملية"
        verbose_name_plural = "سجل العمليات"
        ordering = ["-created", "-id"]

    def __str__(self):
        return f"{self.created:%Y-%m-%d} {self.user} {self.action} {self.target}"

    @classmethod
    def log(cls, user, action, target="", details=""):
        u = user if getattr(user, "is_authenticated", False) else None
        return cls.objects.create(user=u, action=action, target=str(target)[:200], details=details)
