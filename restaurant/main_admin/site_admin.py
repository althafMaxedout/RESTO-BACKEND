from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.html import format_html
from django.views.decorators.debug import sensitive_post_parameters
from rest_framework.authtoken.models import Token, TokenProxy

from ..models import DiningTable, Feedback, LineItem, Order, OrderEvent, Product, Restaurant, Round, Seat, User
from .forms import RestaurantProvisionForm
from .queries import restaurants_with_owners
from .services import provision_restaurant

admin.site.unregister(TokenProxy)


@admin.register(User)
class AccountAdmin(UserAdmin):
    scope = ("Restaurant API access", {"fields": ("restaurant", "role")})
    fieldsets = UserAdmin.fieldsets + (scope,)
    add_fieldsets = UserAdmin.add_fieldsets + (
        ("Restaurant API access", {"fields": ("email", "restaurant", "role")}),
    )
    list_display = ("username", "email", "restaurant", "role", "is_active", "is_superuser")
    list_filter = ("role", *UserAdmin.list_filter)
    list_select_related = ("restaurant",)
    search_fields = (*UserAdmin.search_fields, "restaurant__name")

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if change:
            Token.objects.filter(user=obj).delete()

    def user_change_password(self, request, id, form_url=""):
        response = super().user_change_password(request, id, form_url)
        if request.method == "POST" and response.status_code == 302:
            Token.objects.filter(user_id=id).delete()
        return response


@admin.register(Restaurant)
class RestaurantAdmin(admin.ModelAdmin):
    exclude = ("menu_title", "menu_logo", "menu_theme", "menu_font", "menu_layout", "menu_accent")
    list_display = ("name", "owner_account", "address", "radius_m", "accepting_orders")
    search_fields = ("name",)

    def get_queryset(self, request):
        return restaurants_with_owners()

    @admin.display(description="Restaurant admin")
    def owner_account(self, restaurant):
        if not restaurant.owner_accounts:
            return None
        owner = restaurant.owner_accounts[0]
        url = reverse("admin:restaurant_user_change", args=[owner.pk])
        return format_html(
            '<a href="{}">{}</a>{}', url, owner.email or owner.username,
            "" if owner.is_active else " (disabled)",
        )

    @method_decorator(sensitive_post_parameters("owner_password", "confirm_password"))
    def add_view(self, request, form_url="", extra_context=None):
        if not self.has_add_permission(request):
            raise PermissionDenied

        form = RestaurantProvisionForm(request.POST if request.method == "POST" else None)
        if request.method == "POST" and form.is_valid():
            owner = provision_restaurant(form, request.user)
            if owner:
                self.message_user(request, f"Created {owner.restaurant.name} and the admin account for {owner.email}.")
                return redirect("admin:restaurant_restaurant_changelist")

        request.current_app = self.admin_site.name
        context = {
            **self.admin_site.each_context(request),
            **(extra_context or {}),
            "title": "Add restaurant and admin",
            "opts": self.model._meta,
            "form": form,
            "field_groups": (
                ("Restaurant details", [form[name] for name in form._meta.fields]),
                ("Restaurant admin sign-in", [form[name] for name in (
                    "owner_first_name", "owner_last_name", "owner_email", "owner_password", "confirm_password",
                )]),
            ),
        }
        return TemplateResponse(request, "admin/restaurant/restaurant/provision.html", context)


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("name", "restaurant", "category", "price", "available")
    list_filter = ("restaurant", "available")
    search_fields = ("name",)


class AuditAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Feedback)
class FeedbackAdmin(AuditAdmin):
    list_display = ("seat", "rating", "comment", "updated_at")
    list_select_related = ("seat__table__restaurant",)
    list_filter = ("seat__table__restaurant", "rating")
    exclude = ("visit_hash",)


@admin.register(Order)
class OrderAdmin(AuditAdmin):
    list_display = ("id", "seat", "status", "opened_at", "paid_amount", "payment_method")
    list_select_related = ("seat__table__restaurant",)
    list_filter = ("seat__table__restaurant", "status")
    exclude = ("visit_hash",)


@admin.register(OrderEvent)
class EventAdmin(AuditAdmin):
    list_display = ("id", "order_id", "batch_id", "action", "actor", "created_at")
    list_filter = ("order__seat__table__restaurant", "action")


admin.site.register([DiningTable, Seat, Round, LineItem], AuditAdmin)
