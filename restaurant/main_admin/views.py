from django.contrib.auth import authenticate
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import generics
from rest_framework.exceptions import AuthenticationFailed, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

from .. import openapi
from ..access import StaffToken, rotate_token
from ..api import PublicView, checked
from ..models import Restaurant, User
from ..services import Conflict
from .forms import RestaurantProvisionForm
from .queries import directory, overview
from .serializers import (
    DirectoryFilters,
    OwnerAccount,
    PlatformOverview,
    PlatformCredentials,
    PlatformRestaurant,
    PlatformRestaurantDetails,
    PlatformUser,
    ProvisionRequest,
    platform_session,
)
from .services import provision_restaurant


def is_platform_admin(user):
    return user.is_active and user.is_staff and user.is_superuser


class IsPlatformAdmin(BasePermission):
    def has_permission(self, request, view):
        return request.user.is_authenticated and is_platform_admin(request.user)


@extend_schema(tags=[openapi.MAIN_ADMIN_API])
class Login(PublicView):
    throttle_scope = "login"

    @extend_schema(request=PlatformCredentials, responses=platform_session)
    def post(self, request):
        user = authenticate(request, **checked(PlatformCredentials, request.data))
        if user is None or not is_platform_admin(user):
            raise AuthenticationFailed("Use a platform superuser account.")
        with transaction.atomic():
            locked = User.objects.select_for_update().get(pk=user.pk)
            if not is_platform_admin(locked) or user.password != locked.password:
                raise AuthenticationFailed("Use a platform superuser account.")
            token = rotate_token(locked)
        return Response({
            "token": token.key, "user": PlatformUser(locked).data,
            "expires_at": token.created + StaffToken.lifetime,
        }, headers={"Cache-Control": "no-store"})


@extend_schema(tags=[openapi.MAIN_ADMIN_API])
class Logout(APIView):
    permission_classes = [IsPlatformAdmin]

    @extend_schema(request=None, responses={204: None})
    def post(self, request):
        request.auth.delete()
        return Response(status=204)


@extend_schema(tags=[openapi.MAIN_ADMIN_API])
class Profile(APIView):
    permission_classes = [IsPlatformAdmin]

    @extend_schema(responses=PlatformUser)
    def get(self, request):
        return Response(PlatformUser(request.user).data, headers={"Cache-Control": "no-store"})


@extend_schema(tags=[openapi.MAIN_ADMIN_API])
class Overview(APIView):
    permission_classes = [IsPlatformAdmin]

    @extend_schema(responses=PlatformOverview)
    def get(self, request):
        return Response(PlatformOverview(overview()).data, headers={"Cache-Control": "no-store"})


class DirectoryPagination(PageNumberPagination):
    page_size_query_param = "page_size"
    max_page_size = 100


@extend_schema(tags=[openapi.MAIN_ADMIN_API])
class Restaurants(generics.ListCreateAPIView):
    pagination_class = DirectoryPagination
    permission_classes = [IsPlatformAdmin]
    serializer_class = PlatformRestaurant

    def get_queryset(self):
        return directory(**checked(DirectoryFilters, self.request.query_params))

    @extend_schema(parameters=[DirectoryFilters])
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    @extend_schema(request=ProvisionRequest, responses={201: PlatformRestaurant})
    def post(self, request, *args, **kwargs):
        form = RestaurantProvisionForm(request.data)
        owner = provision_restaurant(form, request.user) if form.is_valid() else None
        if owner is None:
            raise ValidationError({name: list(errors) for name, errors in form.errors.items()})
        restaurant = directory().get(pk=owner.restaurant_id)
        return Response(PlatformRestaurant(restaurant).data, status=201)


@extend_schema(tags=[openapi.MAIN_ADMIN_API])
class RestaurantDetail(APIView):
    permission_classes = [IsPlatformAdmin]

    @extend_schema(request=PlatformRestaurantDetails, responses=PlatformRestaurant)
    def patch(self, request, pk):
        with transaction.atomic():
            restaurant = get_object_or_404(Restaurant.objects.select_for_update(), pk=pk)
            serializer = PlatformRestaurantDetails(restaurant, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            serializer.save()
        return Response(PlatformRestaurant(directory().get(pk=pk)).data)


@extend_schema(tags=[openapi.MAIN_ADMIN_API])
class OwnerDetail(APIView):
    permission_classes = [IsPlatformAdmin]

    @extend_schema(request=OwnerAccount, responses=OwnerAccount)
    def patch(self, request, pk):
        owner = get_object_or_404(User, pk=pk, role=User.Role.ADMIN, restaurant__isnull=False)
        serializer = OwnerAccount(owner, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            serializer.save()
        except IntegrityError as error:
            raise Conflict("A restaurant admin already uses this email.") from error
        return Response(serializer.data)
