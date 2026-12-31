from getpass import getpass

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from restaurant.models import Restaurant, User


class Command(BaseCommand):
    help = "Create a restaurant and its first API admin. No platform permissions are granted."

    def handle(self, *args, **options):
        restaurant = Restaurant(
            name=input("Restaurant name: ").strip(),
            address=input("Address: ").strip(),
            latitude=input("Latitude (up to 6 decimals): ").strip(),
            longitude=input("Longitude (up to 6 decimals): ").strip(),
            radius_m=input("Ordering radius in metres (1-1000): ").strip(),
        )
        try:
            restaurant.full_clean()
            username = input("Restaurant admin username: ").strip()
            owner = User(username=username, role=User.Role.ADMIN, restaurant=restaurant)
            owner.full_clean(exclude=["restaurant", "password"])
            password = getpass("Password: ")
            if password != getpass("Confirm password: "):
                raise CommandError("Passwords did not match.")
            validate_password(password, owner)
        except ValidationError as error:
            raise CommandError(str(error)) from error

        with transaction.atomic():
            restaurant.save()
            owner.restaurant = restaurant
            owner.set_password(password)
            owner.save()
        self.stdout.write(self.style.SUCCESS(f"Created {restaurant.name} and admin {owner.username}."))
