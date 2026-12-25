from django.contrib import admin

from .models import BillingAccount


@admin.register(BillingAccount)
class BillingAccountAdmin(admin.ModelAdmin):
    list_display = ("user", "live", "status", "paid_until", "synced_at")
    list_select_related = ("user",)
    list_filter = ("live", "status")
    search_fields = ("=customer_id", "=subscription_id", "user__email")
    fields = (*list_display, "customer_id", "subscription_id", "price_id")
    readonly_fields = fields

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
