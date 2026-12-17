from django.contrib import messages
from django.shortcuts import redirect
from django.urls import reverse


class ForcePasswordChangeMiddleware:
    """An account with a temporary password can only open the password page until it is changed."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        u = request.user
        if u.is_authenticated and not u.is_superuser:
            flags = getattr(u, "flags", None)
            if flags is not None and flags.must_change_password:
                allowed = (reverse("password_change"), reverse("logout"))
                if request.path not in allowed and not request.path.startswith(("/static/", "/media/")):
                    messages.info(request, "مرحباً! لحماية حسابك، اختر كلمة مرور جديدة خاصة بك قبل المتابعة.")
                    return redirect("password_change")
        return self.get_response(request)
