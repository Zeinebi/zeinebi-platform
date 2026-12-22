import datetime

from django import forms
from django.utils import timezone

from .models import Donation, LedgerEntry, Member, Payment
from .roles import ADMIN, FINANCE, MEDIA, MEMBER, CULTURE, ORGANIZATION, RELATIONS


class PaymentForm(forms.ModelForm):
    class Meta:
        model = Payment
        fields = ["member", "year", "installments", "amount", "date", "note"]
        widgets = {"date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["member"].queryset = Member.objects.filter(active=True)
        self.fields["amount"].required = False
        f = self.fields["date"]
        f.label = "تاريخ الدفع الفعلي"
        f.widget.attrs["max"] = timezone.localdate().isoformat()
        if self.instance.pk and self.instance.date is not None:
            # a payment date already recorded is never changed (a wrong entry is cancelled)
            f.disabled = True
            f.help_text = "لا يمكن تعديل تاريخ الدفع المسجل. إذا كانت الدفعة خاطئة، فألغها مع ذكر السبب، ثم سجّلها من جديد."
        else:
            f.required = True
            f.help_text = ("اليوم الذي سلّم فيه العضو المبلغ فعلاً، وليس تاريخ استحقاق الدفعة."
                           if not self.instance.pk else
                           "هذه الدفعة دون تاريخ دفع فعلي. لا تدخل التاريخ إلا إذا تأكدت منه (من العضو أو من دفتر المالية).")

    def clean_date(self):
        d = self.cleaned_data.get("date")
        if self.fields["date"].disabled:
            return self.instance.date
        if d is None:
            raise forms.ValidationError("أدخل تاريخ الدفع الفعلي.")
        if d > timezone.localdate():
            raise forms.ValidationError("لا يمكن أن يكون تاريخ الدفع في المستقبل.")
        if d < datetime.date(2025, 1, 1):
            raise forms.ValidationError("لا يمكن أن يسبق تاريخ الدفع بداية الاشتراكات (2025).")
        return d


class PaymentEditForm(PaymentForm):
    """Management page: also old payments of members who are no longer active."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["member"].queryset = Member.objects.all()
        self.fields["date"].widget.format = "%Y-%m-%d"


class ProfileForm(forms.ModelForm):
    class Meta:
        model = Member
        fields = ["phone"]


class MemberForm(forms.ModelForm):
    class Meta:
        model = Member
        fields = ["name", "phone", "category", "active", "joined"]
        widgets = {"joined": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
                   "phone": forms.TextInput(attrs={"dir": "ltr", "inputmode": "tel"})}


class AccountForm(forms.Form):
    """Create or edit a login account from the site (no Django admin)."""
    ROLE_CHOICES = [(MEMBER, "عضو"), (FINANCE, "المسؤول المالي"), (MEDIA, "المسؤول الإعلامي"),
                    (CULTURE, CULTURE), (ORGANIZATION, ORGANIZATION), (RELATIONS, RELATIONS), (ADMIN, "المدير")]

    username = forms.RegexField(label="اسم المستخدم", max_length=150, regex=r"^[A-Za-z0-9_.-]+$",
                                error_messages={"invalid": "يُسمح بالحروف اللاتينية والأرقام والرموز (. _ -) فقط."},
                                widget=forms.TextInput(attrs={"dir": "ltr", "autocomplete": "off"}))
    full_name = forms.CharField(label="الاسم الكامل", max_length=150)
    role = forms.ChoiceField(label="الدور", choices=ROLE_CHOICES)
    member = forms.ModelChoiceField(label="العضو المرتبط", queryset=Member.objects.none(), required=False,
                                    empty_label="— لا يوجد —",
                                    help_text="ليتمكن صاحب الحساب من الاطلاع على اشتراكاته في صفحة «مساحتي الشخصية».")
    is_active = forms.BooleanField(label="الحساب مفعل", required=False, initial=True)

    def __init__(self, *a, user=None, **kw):
        super().__init__(*a, **kw)
        self.user = user
        qs = Member.objects.filter(user__isnull=True)
        if user is not None and hasattr(user, "member"):
            qs = qs | Member.objects.filter(pk=user.member.pk)
        self.fields["member"].queryset = qs.order_by("name")
        if user is not None:
            self.fields["username"].disabled = True
            self.fields["username"].initial = user.username

    def clean_username(self):
        from django.contrib.auth.models import User
        name = self.cleaned_data["username"]
        if self.user is None and User.objects.filter(username__iexact=name).exists():
            raise forms.ValidationError("اسم المستخدم هذا محجوز. اختر اسماً آخر.")
        return name


class PasswordRequestForm(forms.Form):
    username = forms.CharField(label="اسم المستخدم (إن كنت تتذكره)", max_length=150, required=False,
                               widget=forms.TextInput(attrs={"dir": "ltr", "autocomplete": "username"}))
    name = forms.CharField(label="الاسم الكامل", max_length=150)
    phone = forms.CharField(label="الهاتف", max_length=30,
                            widget=forms.TextInput(attrs={"dir": "ltr", "inputmode": "tel"}))
    note = forms.CharField(label="ملاحظة (اختيارية)", max_length=300, required=False,
                           widget=forms.Textarea(attrs={"rows": 3}))
    website = forms.CharField(required=False, widget=forms.HiddenInput)  # bots fill it

    def clean(self):
        d = super().clean()
        if d.get("website"):
            raise forms.ValidationError("الطلب غير صالح. يرجى إعادة المحاولة.")
        return d


class RealDateForm(forms.ModelForm):
    """Donations and ledger lines: the real date is required for a new entry, never changed once
    recorded, and can be filled for an old entry imported without one, once verified."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        f = self.fields["date"]
        f.label = "التاريخ الفعلي"
        f.widget = forms.DateInput(attrs={"type": "date", "max": timezone.localdate().isoformat()}, format="%Y-%m-%d")
        y = self.fields["year"]
        y.required = False
        y.help_text = "السنة التي يُحتسب فيها المبلغ في التقارير. اتركها فارغة لتؤخذ من التاريخ."
        if self.instance.pk and self.instance.date is not None:
            f.disabled = True
            f.help_text = "لا يمكن تعديل التاريخ المسجل."
        elif self.instance.pk:
            f.required = False
            f.help_text = "سجل منقول من التقرير السنوي دون تاريخ. لا تدخل التاريخ إلا إذا تأكدت منه."
        else:
            f.required = True

    def clean_date(self):
        d = self.cleaned_data.get("date")
        if self.fields["date"].disabled:
            return self.instance.date
        if d is None and not self.instance.pk:
            raise forms.ValidationError("أدخل التاريخ الفعلي.")
        if d and d > timezone.localdate():
            raise forms.ValidationError("لا يمكن أن يكون التاريخ في المستقبل.")
        return d


class DonationForm(RealDateForm):
    class Meta:
        model = Donation
        fields = ["donor_name", "member", "amount", "campaign", "year", "date"]


class LedgerForm(RealDateForm):
    class Meta:
        model = LedgerEntry
        fields = ["kind", "label", "amount", "year", "date", "carryover", "note"]
