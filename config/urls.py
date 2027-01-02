from django.conf import settings
from django.contrib import admin
from django.urls import include, path

api = [
    path("main-admin/", include("restaurant.main_admin.urls")),
    path("", include("restaurant.identity.urls")),
    path("", include("restaurant.restaurant_admin.urls")),
    path("", include("restaurant.cashier.urls")),
    path("waiter/", include("restaurant.waiter.urls")),
    path("", include("restaurant.customer.urls")),
]

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include(api)),
]

if settings.DEBUG:
    from drf_spectacular.views import SpectacularJSONAPIView, SpectacularSwaggerView

    urlpatterns += [
        path("api/schema/", SpectacularJSONAPIView.as_view(), name="schema"),
        path("swagger/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger"),
    ]
