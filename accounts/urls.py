from allauth.account import views as auth
from django.urls import path

from . import views

app_name = "accounts"

# Aliases let application templates use one namespace while allauth keeps
# its canonical reverse names and the rest of its recovery routes.
urlpatterns = [
    path("signup/", auth.signup, name="signup"),
    path("login/", auth.login, name="login"),
    path("logout/", auth.logout, name="logout"),
    path("profile/", views.profile, name="profile"),
]
