from django.urls import include, path
from rest_framework.routers import SimpleRouter

from .billing import Collect
from .items import BillItems
from .refunds import RefundBill
from .history import Payments, PrintBill, Reconcile, Register, UpiCode
from .views import Events, Orders, Payment, RoundUpdate

router = SimpleRouter()
router.register("orders", Orders, basename="order")

urlpatterns = [
    path("collections/", Collect.as_view()),
    path("collections/<uuid:request_id>/", Reconcile.as_view()),
    path("register/", Register.as_view()),
    path("payments/", Payments.as_view()),
    path("orders/<int:pk>/items/", BillItems.as_view()),
    path("orders/<int:pk>/receipt/", PrintBill.as_view()),
    path("orders/<int:pk>/refund/", RefundBill.as_view()),
    path("orders/<int:pk>/upi-qr/", UpiCode.as_view()),
    path("orders/<int:pk>/rounds/<int:batch_id>/", RoundUpdate.as_view()),
    path("orders/<int:pk>/payment/", Payment.as_view()),
    path("events/", Events.as_view()),
    path("", include(router.urls)),
]
