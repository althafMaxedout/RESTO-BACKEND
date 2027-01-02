from django.urls import path

from .views import Handoff, OpenOrders, ServeRound

urlpatterns = [
    path("orders/", OpenOrders.as_view()),
    path("orders/<int:pk>/handoff/", Handoff.as_view()),
    path("orders/<int:pk>/rounds/<int:batch_id>/serve/", ServeRound.as_view()),
]
