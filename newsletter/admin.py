"""Save drafts in Django admin. A separate, explicit review approves the audience."""
from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html

from .campaigns import ReviewError, approve, review
from .models import Campaign, Delivery, Subscriber


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Subscriber)
class SubscriberAdmin(ReadOnlyAdmin):
    list_display = ("id", "email", "status", "requested_at", "confirmed_at", "stopped_at")
    list_filter = ("status",)
    search_fields = ("=email",)
    exclude = ("fingerprint", "consent_id")


@admin.register(Delivery)
class DeliveryAdmin(ReadOnlyAdmin):
    list_display = ("campaign", "id", "status", "attempts", "completed_at", "last_error")
    list_filter = ("status", "campaign")
    list_select_related = ("campaign",)
    search_fields = ("=provider_id",)
    exclude = ("consent_id", "subscriber")


@admin.register(Campaign)
class CampaignAdmin(admin.ModelAdmin):
    list_display = ("subject", "updated_at", "queued_at", "queued_by", "summary")
    fields = ("subject", "body", "queued_at", "queued_by", "summary")
    readonly_fields = ("queued_at", "queued_by", "summary")
    ordering = ("-updated_at",)

    def get_urls(self):
        return [
            path("<int:pk>/review/", self.admin_site.admin_view(self.review_view),
                 name="newsletter_campaign_review"),
        ] + super().get_urls()

    def has_change_permission(self, request, obj=None):
        return (obj is None or obj.queued_at is None) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return bool(obj and not obj.queued_at and super().has_delete_permission(request, obj))

    def save_model(self, request, obj, form, change):
        if change and Campaign.objects.select_for_update().get(pk=obj.pk).queued_at:
            raise PermissionDenied
        super().save_model(request, obj, form, change)

    @admin.display(description="Deliveries")
    def summary(self, obj):
        if not obj or not obj.pk:
            return "Save a draft, then open it for review."
        if not obj.queued_at:
            return format_html(
                '<a href="{}">Review saved draft</a>',
                reverse("admin:newsletter_campaign_review", args=[obj.pk]),
            )
        counts = obj.deliveries.values("status").annotate(total=Count("pk")).order_by("status")
        return ", ".join(f"{Delivery.Status(item['status']).label} ({item['total']})" for item in counts)

    def review_view(self, request, pk):
        campaign = get_object_or_404(Campaign, pk=pk)
        if not self.has_view_permission(request, campaign):
            raise PermissionDenied
        can_send = self.has_change_permission(request, campaign) and request.user.has_perm(
            "newsletter.send_campaign"
        )
        if request.method == "POST" and not can_send:
            raise PermissionDenied
        if campaign.queued_at:
            return redirect("admin:newsletter_campaign_change", pk)
        if request.method == "POST" and request.POST.get("approve") == "yes":
            try:
                count = approve(pk, request.user, request.POST.get("token", ""))
            except ReviewError as exc:
                self.message_user(request, str(exc), level=messages.ERROR)
            else:
                unit = "delivery" if count == 1 else "deliveries"
                self.log_change(request, campaign, f"Approved {count} newsletter {unit}.")
                self.message_user(request, f"Queued {count} {unit} for the newsletter worker.")
                return redirect("admin:newsletter_campaign_change", pk)
        return TemplateResponse(request, "admin/newsletter/campaign/review.html", {
            **self.admin_site.each_context(request),
            "title": "Review newsletter",
            "campaign": campaign,
            "can_send": can_send,
            "enabled": settings.NEWSLETTER_ENABLED,
            **review(campaign, request.user),
        })
