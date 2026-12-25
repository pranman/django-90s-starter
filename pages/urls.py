from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("app/", views.workspace, name="workspace"),
    path("app/pro/", views.pro, name="pro"),
    path("app/pro/export/", views.export, name="export"),
    path("app/save/<slug:key>/", views.save, name="save"),
    path("app/remove/<slug:key>/", views.remove, name="remove"),
]
