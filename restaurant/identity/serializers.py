from rest_framework import serializers

from ..models import User


class Credentials(serializers.Serializer):
    username = serializers.CharField(max_length=150, required=False)
    email = serializers.EmailField(max_length=254, required=False, write_only=True)
    password = serializers.CharField(trim_whitespace=False, write_only=True, max_length=256)
    role = serializers.ChoiceField(choices=User.Role.choices, required=False, write_only=True)

    def validate(self, attrs):
        if ("username" in attrs) == ("email" in attrs):
            raise serializers.ValidationError("Enter either your email or your username.")
        if "email" in attrs:
            attrs["email"] = attrs["email"].lower()
            attrs.setdefault("role", User.Role.ADMIN)
        return attrs
