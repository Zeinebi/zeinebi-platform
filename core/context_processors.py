from .roles import ADMIN, BUREAU_POSTS, FINANCE, MEDIA, can_edit_finance, has_role


def roles(request):
    u = request.user
    return {
        "is_finance": has_role(u, FINANCE),
        "can_edit_finance": can_edit_finance(u),
        "is_media": has_role(u, MEDIA),
        "is_admin": has_role(u, ADMIN),
        "my_posts": list(u.groups.filter(name__in=BUREAU_POSTS).values_list("name", flat=True))
                    if u.is_authenticated else [],
        "my_member": getattr(u, "member", None) if u.is_authenticated else None,
    }
