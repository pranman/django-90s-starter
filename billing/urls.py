from django.urls import path

from . import views

app_name = "billing"
urlpatterns = [
    path("", views.plans, name="plans"),
    path("demo/", views.demo, name="demo"),
    path("checkout/", views.checkout, name="checkout"),
    path("success/", views.success, name="success"),
    path("portal/", views.portal, name="portal"),
    path("webhook/", views.webhook, name="webhook"),
]
