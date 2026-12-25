from django.urls import path
from django.views.generic import TemplateView

from . import views

app_name = "newsletter"
urlpatterns = [
    path("", views.signup, name="signup"),
    path("requested/", TemplateView.as_view(
        template_name="newsletter/result.html", extra_context={"state": "requested"}
    ), name="requested"),
    path("confirm/<str:token>/", views.confirm, name="confirm"),
    path("unsubscribe/<str:token>/", views.unsubscribe, name="unsubscribe"),
    path("resend/", views.webhook, name="webhook"),
]
