from django.urls import path

from .views import Login, Logout, OwnerDetail, Profile, RestaurantDetail, Restaurants

urlpatterns = [
    path("login/", Login.as_view()),
    path("logout/", Logout.as_view()),
    path("me/", Profile.as_view()),
    path("restaurants/", Restaurants.as_view()),
    path("restaurants/<int:pk>/", RestaurantDetail.as_view()),
    path("owners/<int:pk>/", OwnerDetail.as_view()),
]
