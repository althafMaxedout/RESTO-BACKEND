from django.db.models import Prefetch

from ..models import Restaurant, User


def restaurants_with_owners():
    return Restaurant.objects.order_by("name", "id").prefetch_related(
        Prefetch(
            "user_set",
            queryset=User.objects.filter(role=User.Role.ADMIN),
            to_attr="owner_accounts",
        )
    )
