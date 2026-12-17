from django import forms

from .models import Member, Message, Payment
from .roles import ADMIN, FINANCE, MEDIA, MEMBER, CULTURE, ORGANIZATION, RELATIONS


class ContactForm(forms.ModelForm):
    class Meta:
        model = Message
        fields = ["name", "phone", "body"]
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "الاسم الكامل", "autocomplete": "name"}),
            "phone": forms.TextInput(attrs={"placeholder": "مثال: 22 00 00 00", "inputmode": "tel", "autocomplete": "tel", "dir": "ltr"}),
            "body": forms.Textarea(attrs={"rows": 5, "placeholder": "اكتب رسالتك هنا…"}),
        }


class PaymentForm(forms.ModelForm):
    class Meta:
        model = Payment
        fields = ["member", "year", "installments", "amount", "date", "note"]
        widgets = {"date": forms.DateInput(attrs={"type": "date"})}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["member"].queryset = Member.objects.filter(active=True)
        self.fields["amount"].required = False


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
    ROLE_CHOICES = [(MEMBER, "عضو"), (FINANCE, "مسؤول المالية"), (MEDIA, "مسؤول الإعلام"),
                    (CULTURE, CULTURE), (ORGANIZATION, ORGANIZATION), (RELATIONS, RELATIONS), (ADMIN, "المدير")]

    username = forms.RegexField(label="اسم المستخدم", max_length=150, regex=r"^[A-Za-z0-9_.-]+$",
                                error_messages={"invalid": "حروف لاتينية وأرقام و . _ - فقط."},
                                widget=forms.TextInput(attrs={"dir": "ltr", "autocomplete": "off"}))
    full_name = forms.CharField(label="الاسم الكامل", max_length=150)
    role = forms.ChoiceField(label="الدور", choices=ROLE_CHOICES)
    member = forms.ModelChoiceField(label="مربوط بالعضو", queryset=Member.objects.none(), required=False,
                                    empty_label="— بدون —",
                                    help_text="لكي يرى صاحب الحساب اشتراكاته في «فضائي».")
    is_active = forms.BooleanField(label="الحساب مفعّل", required=False, initial=True)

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
            raise forms.ValidationError("اسم المستخدم مستعمل.")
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
            raise forms.ValidationError("طلب غير صالح.")
        return d
