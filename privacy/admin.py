from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html

from .models import ErasureRequest


@admin.register(ErasureRequest)
class ErasureRequestAdmin(admin.ModelAdmin):
    list_display = ("id", "requested_at", "state", "closed_at", "notification_failed", "review")
    list_filter = ("state", "notification_failed")
    search_fields = ("=id", "=user__email")
    readonly_fields = ("id", "requested_at", "state", "closed_at", "notification_failed", "review")
    fields = readonly_fields
    actions = None

    def has_view_permission(self, request, obj=None):
        return request.user.has_perm("privacy.review_erasure")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description="Review")
    def review(self, obj):
        if obj.user_id or obj.notification_failed:
            label = "Review request" if obj.user_id else "Check notification"
            return format_html('<a href="{}">{}</a>', reverse("privacy:review", args=[obj.pk]), label)
        return "Closed"
