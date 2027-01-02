from django.urls import include, path
from rest_framework.routers import SimpleRouter

from .views import Areas, Cashiers, FeedbackList, Overview, Products, RestaurantSettings, Sales, Tables, Waiters
from .removal import RemoveVariant

from .analytics import Analytics
from .seating import TableQR, Transfer
from .catalog import Categories, Groups, Upload, PictureView

router = SimpleRouter()
router.register("areas", Areas, basename="area")
router.register("categories", Categories, basename="category")
router.register("addon-groups", Groups, basename="addon-group")
router.register("cashiers", Cashiers, basename="cashier")
router.register("waiters", Waiters, basename="waiter")
router.register("products", Products, basename="product")
router.register("tables", Tables, basename="table")

urlpatterns = [
    path("reports/analytics/", Analytics.as_view()),
    path("orders/<int:pk>/transfer/", Transfer.as_view()),
    path("tables/<int:pk>/qr/", TableQR.as_view()),
    path("images/", Upload.as_view()),
    path("images/<uuid:pk>/", PictureView.as_view()),
    path("restaurant/", RestaurantSettings.as_view()),
    path("variants/<int:pk>/", RemoveVariant.as_view()),
    path("feedback/", FeedbackList.as_view()),
    path("reports/overview/", Overview.as_view()),
    path("reports/sales/", Sales.as_view()),
    path("", include(router.urls)),
]
