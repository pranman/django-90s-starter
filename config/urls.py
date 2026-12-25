from allauth.account.decorators import secure_admin_login
from django.conf import settings
from django.contrib import admin
from django.urls import include, path

# Keep staff logins behind the same checks and throttles as user logins.
admin.site.login = secure_admin_login(admin.site.login)
admin.site.site_header = f"{settings.SITE_NAME} administration"
admin.site.site_title = settings.SITE_NAME

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("accounts.urls")),
    path("accounts/", include("allauth.urls")),
    path("billing/", include("billing.urls")),
    path("region/", include("regions.urls")),
    path("privacy/", include("privacy.urls")),
    path("newsletter/", include("newsletter.urls")),
    path("", include("pages.urls")),
]
