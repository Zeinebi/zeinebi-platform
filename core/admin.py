from django.contrib import admin
from django.utils import timezone

from .models import Achievement, Donation, LedgerEntry, Member, Message, News, Payment

admin.site.site_header = "إدارة منصة مكتب شباب منظمة بلات للتكافل الاجتماعي والتنمية"
admin.site.site_title = "إدارة المنصة"
admin.site.index_title = "لوحة الإدارة"
admin.site.site_url = "/"
# Bureau officers use the site pages; the Django admin stays only as a technical fallback.
admin.site.has_permission = lambda request: request.user.is_active and request.user.is_superuser


class PaymentInline(admin.TabularInline):
    model = Payment
    extra = 0
    fields = ("year", "installments", "amount", "date", "note")


@admin.register(Member)
class MemberAdmin(admin.ModelAdmin):
    list_per_page = 20
    list_display = ("name", "category", "phone", "active", "paid_this_year", "arrears_this_year", "user")
    list_filter = ("category", "active")
    search_fields = ("name", "phone")
    autocomplete_fields = ("user",)
    inlines = [PaymentInline]

    @admin.display(description="المدفوع هذه السنة")
    def paid_this_year(self, obj):
        return obj.year_paid(timezone.localdate().year)

    @admin.display(description="المتأخرات هذه السنة")
    def arrears_this_year(self, obj):
        return obj.year_arrears(timezone.localdate().year)


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_per_page = 20
    list_display = ("member", "year", "installments", "amount", "date", "recorded_by")
    list_filter = ("year",)
    search_fields = ("member__name",)
    autocomplete_fields = ("member",)
    date_hierarchy = "date"

    def save_model(self, request, obj, form, change):
        if not obj.recorded_by_id:
            obj.recorded_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(Donation)
class DonationAdmin(admin.ModelAdmin):
    list_per_page = 20
    list_display = ("donor_name", "amount", "campaign", "date")
    list_filter = ("campaign",)
    search_fields = ("donor_name",)
    autocomplete_fields = ("member",)


@admin.register(LedgerEntry)
class LedgerEntryAdmin(admin.ModelAdmin):
    list_per_page = 20
    list_display = ("label", "kind", "amount", "date")
    list_filter = ("kind",)
    search_fields = ("label",)
    date_hierarchy = "date"


@admin.register(Achievement)
class AchievementAdmin(admin.ModelAdmin):
    list_per_page = 20
    list_display = ("text", "year", "category", "order")
    list_filter = ("year", "category")
    list_editable = ("order",)


@admin.register(News)
class NewsAdmin(admin.ModelAdmin):
    list_per_page = 20
    list_display = ("title", "is_public", "published", "created", "author")
    list_filter = ("is_public", "published")
    search_fields = ("title", "body")

    def save_model(self, request, obj, form, change):
        if not obj.author_id:
            obj.author = request.user
        super().save_model(request, obj, form, change)


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    list_per_page = 20
    list_display = ("name", "kind", "phone", "created", "handled")
    list_filter = ("kind", "handled")
    list_editable = ("handled",)
    search_fields = ("name", "phone", "body")
