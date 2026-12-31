from django.urls import path

from .views import Login, Logout, Profile

urlpatterns = [
    path("auth/login/", Login.as_view()),
    path("auth/logout/", Logout.as_view()),
    path("me/", Profile.as_view()),
]
