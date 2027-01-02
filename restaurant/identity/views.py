from django.contrib.auth import authenticate
from django.db import transaction
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.response import Response
from rest_framework.views import APIView

from .. import openapi, queries
from ..access import IsRestaurantMember, StaffToken, has_restaurant_role, rotate_token
from ..api import PublicView, checked
from ..models import User
from ..serializers import RestaurantSerializer, StaffSerializer
from .serializers import Credentials


@extend_schema(tags=[openapi.STAFF_LOGIN])
class Login(PublicView):
    throttle_scope = "login"

    @extend_schema(
        summary="Sign in as a restaurant admin or cashier",
        request=Credentials, responses={200: openapi.login_response},
        description=(
            "Send either email or username with the password. Send role 'cashier' for cashier email sign-in. "
            "This replaces the account's previous token. Use Token followed by a space and the returned token."
        ),
    )
    def post(self, request):
        credentials = checked(Credentials, request.data)
        required_role = credentials.pop("role", None)
        email = credentials.pop("email", None)
        if email is not None:
            credentials["username"] = (
                queries.staff_with_email(email, required_role).values_list("username", flat=True).first() or ""
            )
        user = authenticate(request, **credentials)
        if user is None or not has_restaurant_role(user):
            raise AuthenticationFailed("Invalid staff credentials.")
        with transaction.atomic():
            locked = User.objects.select_for_update().get(pk=user.pk)
            if not has_restaurant_role(locked) or user.password != locked.password:
                raise AuthenticationFailed("Invalid staff credentials.")
            if email is not None and locked.email.lower() != email:
                raise AuthenticationFailed("Invalid staff credentials.")
            if required_role and locked.role != required_role:
                if required_role == User.Role.WAITER:
                    raise AuthenticationFailed("Sign in with a waiter account.")
                raise AuthenticationFailed("Sign in with a restaurant admin account."
                                           if required_role == User.Role.ADMIN
                                           else "Sign in with a cashier account.")
            token = rotate_token(locked)
        return Response({
            "token": token.key, "expires_at": token.created + StaffToken.lifetime,
            "user": StaffSerializer(locked).data, "restaurant_id": locked.restaurant_id,
        }, headers={"Cache-Control": "no-store"})


@extend_schema(tags=[openapi.STAFF_LOGIN])
class Logout(APIView):
    permission_classes = [IsRestaurantMember]

    @extend_schema(summary="Revoke the current staff token", request=None, responses={204: None})
    def post(self, request):
        request.auth.delete()
        return Response(status=204)


@extend_schema(tags=[openapi.STAFF_LOGIN])
class Profile(APIView):
    permission_classes = [IsRestaurantMember]

    @extend_schema(summary="Check the signed-in account and restaurant", responses=openapi.profile)
    def get(self, request):
        return Response({
            "user": StaffSerializer(request.user).data,
            "restaurant": RestaurantSerializer(request.user.restaurant).data,
        })
