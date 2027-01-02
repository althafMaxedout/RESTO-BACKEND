from datetime import timedelta

from django.utils import timezone
from rest_framework.authentication import TokenAuthentication
from rest_framework.authtoken.models import Token
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import BasePermission

from .models import User


def rotate_token(user):
    """Replace the token while the caller holds the account row lock."""
    Token.objects.filter(user=user).delete()
    token = Token.objects.create(user=user)
    user.last_login = timezone.now()
    user.save(update_fields=["last_login"])
    return token


class StaffToken(TokenAuthentication):
    lifetime = timedelta(hours=12)

    def authenticate_credentials(self, key):
        user, token = super().authenticate_credentials(key)
        if timezone.now() >= token.created + self.lifetime:
            raise AuthenticationFailed("Session expired. Sign in again.")
        return user, token


def has_restaurant_role(user):
    return (user.is_authenticated and user.is_active and user.restaurant_id is not None
            and user.role in User.Role.values and not user.is_superuser and not user.is_staff)


class IsRestaurantMember(BasePermission):
    def has_permission(self, request, view):
        return has_restaurant_role(request.user)


class IsStaff(IsRestaurantMember):
    def has_permission(self, request, view):
        return super().has_permission(request, view) and request.user.role in (User.Role.ADMIN, User.Role.CASHIER)


class IsWaiter(IsRestaurantMember):
    def has_permission(self, request, view):
        return super().has_permission(request, view) and request.user.role == User.Role.WAITER


class IsOwner(IsStaff):
    def has_permission(self, request, view):
        return super().has_permission(request, view) and request.user.role == User.Role.ADMIN


def may(user, permission):
    return has_restaurant_role(user) and (
        user.role == User.Role.ADMIN or (user.role == User.Role.CASHIER and getattr(user, permission))
    )


class CanViewTables(IsStaff):
    def has_permission(self, request, view):
        return may(request.user, "can_view_tables")


class CanManageProducts(IsStaff):
    def has_permission(self, request, view):
        return may(request.user, "can_add_products")


class CanTransfer(CanViewTables):
    def has_permission(self, request, view):
        return super().has_permission(request, view) and may(request.user, "can_transfer")
