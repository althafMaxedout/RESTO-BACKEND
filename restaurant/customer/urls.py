from django.urls import path

from .views import GuestFeedback, GuestOrder, Menu, MenuProducts

urlpatterns = [
    path("menu/<uuid:code>/", Menu.as_view(), name="menu"),
    path("menu/<uuid:code>/products/", MenuProducts.as_view()),
    path("menu/<uuid:code>/feedback/", GuestFeedback.as_view()),
    path("menu/<uuid:code>/order/", GuestOrder.as_view()),
]
