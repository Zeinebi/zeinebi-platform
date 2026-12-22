from django.contrib import messages
from django.shortcuts import redirect
from django.urls import reverse


class NewYearMiddleware:
    """On the first request of each day, make sure the current year exists where the site
    needs it (the subscription schedule), and keep a copy of the database (daily backup),
    even if the daily cron job is not set up."""
    _checked = None

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.utils import timezone
        today = timezone.localdate()
        if NewYearMiddleware._checked != today:
            from . import subscriptions as subs
            try:
                subs.ensure_plans(today)
                NewYearMiddleware._checked = today
            except Exception:  # never block a page for this; retried on the next request
                pass
            from django.conf import settings
            if not settings.TESTING:
                try:
                    from .backup import backup_db
                    backup_db()  # once a day, last 14 kept
                except Exception:
                    pass
        return self.get_response(request)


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
                    messages.info(request, "مرحباً. لحماية حسابك، يرجى اختيار كلمة مرور جديدة خاصة بك قبل المتابعة.")
                    return redirect("password_change")
        return self.get_response(request)
