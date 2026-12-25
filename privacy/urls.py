from django.urls import path
from django.views.generic import TemplateView

from . import views

app_name = "privacy"
urlpatterns = [
    path("", TemplateView.as_view(template_name="privacy/policy.html"), name="policy"),
    path("cookies/", TemplateView.as_view(template_name="privacy/cookies.html"), name="cookies"),
    path("terms/", TemplateView.as_view(template_name="privacy/terms.html"), name="terms"),
    path("preferences/", TemplateView.as_view(template_name="privacy/preferences.html"), name="preferences"),
    path("consent/", views.consent, name="consent"),
    path("erase/", views.erase, name="erase"),
    path("review/<uuid:pk>/", views.review, name="review"),
]
