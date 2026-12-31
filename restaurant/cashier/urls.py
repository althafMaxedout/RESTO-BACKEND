from django.urls import include, path
from rest_framework.routers import SimpleRouter

from .billing import Collect
from .views import Events, Orders, Payment, RoundUpdate

router = SimpleRouter()
router.register("orders", Orders, basename="order")

urlpatterns = [
    path("collections/", Collect.as_view()),
    path("orders/<int:pk>/rounds/<int:batch_id>/", RoundUpdate.as_view()),
    path("orders/<int:pk>/payment/", Payment.as_view()),
    path("events/", Events.as_view()),
    path("", include(router.urls)),
]
