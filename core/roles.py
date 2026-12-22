"""The five user types of the platform.

1. Visitor  — anonymous, no account.
2. Member   — group MEMBER: sees own profile, own subscriptions, internal news.
3. Finance  — group FINANCE: records payments, donations, income/expenses; exports.
4. Media    — group MEDIA: publishes news and achievements.
5. Admin    — group ADMIN (or superuser): everything, incl. members, accounts and roles.
"""
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

MEMBER = "عضو"
FINANCE = "مسؤول المالية"
MEDIA = "مسؤول الإعلام"
ADMIN = "المدير"
# bureau posts: same access as a member, shown as their role
CULTURE = "مسؤول الثقافة"
ORGANIZATION = "مسؤول التنظيم"
RELATIONS = "مسؤول العلاقات الخارجية"
BUREAU_POSTS = [CULTURE, ORGANIZATION, RELATIONS]

# The constants above are the group names stored in the database: never change them.
# These are only the titles shown on the site.
LABELS = {FINANCE: "المسؤول المالي", MEDIA: "المسؤول الإعلامي"}


def label(role):
    return LABELS.get(role, role)


# model -> actions, per staff group (used by the seed command to build the groups)
GROUP_PERMISSIONS = {
    FINANCE: {
        "payment": ["add", "change", "delete", "view"],
        "donation": ["add", "change", "delete", "view"],
        "ledgerentry": ["add", "change", "delete", "view"],
        "member": ["view"],
    },
    MEDIA: {
        "news": ["add", "change", "delete", "view"],
        "achievement": ["add", "change", "delete", "view"],
        "message": ["view"],
    },
    ADMIN: {
        "member": ["add", "change", "delete", "view"],
        # money is the finance officer's job: the admin only views it
        "payment": ["view"],
        "donation": ["view"],
        "ledgerentry": ["view"],
        "news": ["add", "change", "delete", "view"],
        "achievement": ["add", "change", "delete", "view"],
        "message": ["add", "change", "delete", "view"],
        "user": ["add", "change", "delete", "view"],
        "group": ["view"],
    },
}
STAFF_GROUPS = [FINANCE, MEDIA, ADMIN]


def has_role(user, role):
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if role != ADMIN and user.groups.filter(name=ADMIN).exists():
        return True  # admin can do everything the others do
    return user.groups.filter(name=role).exists()


def can_edit_finance(user):
    """Only the finance officer records money (superuser kept as a technical fallback)."""
    return user.is_authenticated and (
        user.is_superuser or user.groups.filter(name=FINANCE).exists())


def role_required(*roles):
    def deco(view):
        @login_required
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not any(has_role(request.user, r) for r in roles):
                raise PermissionDenied
            return view(request, *args, **kwargs)
        return wrapper
    return deco
