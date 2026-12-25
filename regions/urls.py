from django.urls import path

from .views import select_region

app_name = "regions"
urlpatterns = [path("", select_region, name="select")]
