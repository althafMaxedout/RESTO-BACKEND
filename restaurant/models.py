from decimal import Decimal
from uuid import uuid4

from django.contrib.auth.models import AbstractUser
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.conf import settings
from django.utils import timezone
from django.db.models import Q
from django.db.models.functions import Lower


def bounds(low, high):
    return [MinValueValidator(low), MaxValueValidator(high)]


class MenuImage(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    restaurant = models.ForeignKey("Restaurant", on_delete=models.CASCADE)
    content = models.BinaryField()


def default_currency():
    return settings.RESTAURANT_CURRENCY


class Restaurant(models.Model):
    class Theme(models.TextChoices):
        FOREST = "forest", "Forest"
        CLAY = "clay", "Terracotta"
        COAST = "coast", "Coast"
        BERRY = "berry", "Berry"
        MIDNIGHT = "midnight", "Midnight"

    class Font(models.TextChoices):
        CLASSIC = "classic", "Classic"
        MODERN = "modern", "Modern"
        ROUNDED = "rounded", "Rounded"

    class Layout(models.TextChoices):
        CARDS = "cards", "Cards"
        LIST = "list", "List"

    menu_title = models.CharField(max_length=80, blank=True)
    menu_logo = models.ForeignKey(MenuImage, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    menu_theme = models.CharField(max_length=16, choices=Theme.choices, default=Theme.FOREST)
    menu_font = models.CharField(max_length=16, choices=Font.choices, default=Font.CLASSIC)
    menu_layout = models.CharField(max_length=16, choices=Layout.choices, default=Layout.CARDS)
    menu_accent = models.CharField(max_length=7, blank=True)
    currency = models.CharField(max_length=3, default=default_currency, editable=False)
    time_zone = models.CharField(max_length=64, default=settings.TIME_ZONE)
    description = models.TextField(max_length=1000, blank=True)
    email = models.EmailField(blank=True)
    whatsapp = models.CharField(max_length=32, blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    country = models.CharField(max_length=80, blank=True)
    hours = models.JSONField(default=list, blank=True)
    holidays = models.JSONField(default=list, blank=True)
    automatic_hours = models.BooleanField(default=False)
    allow_additional = models.BooleanField(null=True, blank=True, default=None)
    auto_accept = models.BooleanField(default=False)
    instructions = models.BooleanField(default=True)
    max_quantity = models.PositiveSmallIntegerField(default=99, validators=bounds(1, 99))
    # Retain historical configuration only. New orders have no assumed preparation time.
    prep_minutes = models.PositiveSmallIntegerField(null=True, editable=False)
    cash = models.BooleanField(default=True)
    upi = models.BooleanField(default=True)
    card = models.BooleanField(default=True)
    upi_address = models.CharField(max_length=100, blank=True)
    receipt_registration = models.CharField(max_length=100, blank=True)
    receipt_footer = models.CharField(max_length=200, blank=True)
    partial_payments = models.BooleanField(default=True)
    split_payments = models.BooleanField(default=True)
    name = models.CharField(max_length=120)
    address = models.CharField(max_length=300)
    contact_phone = models.CharField(max_length=32, blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, validators=bounds(-90, 90))
    longitude = models.DecimalField(max_digits=9, decimal_places=6, validators=bounds(-180, 180))
    radius_m = models.PositiveIntegerField(validators=bounds(1, 1000))
    accepting_orders = models.BooleanField(default=True)
    requires_location = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class User(AbstractUser):
    class Role(models.TextChoices):
        ADMIN = "admin", "Restaurant admin"
        CASHIER = "cashier", "Cashier"
        WAITER = "waiter", "Waiter"

    restaurant = models.ForeignKey(Restaurant, on_delete=models.PROTECT, null=True, blank=True)
    role = models.CharField(max_length=12, choices=Role, blank=True)
    can_view_tables = models.BooleanField(default=True)
    can_add_products = models.BooleanField(default=False)
    can_add_items = models.BooleanField(default=False)
    can_collect = models.BooleanField(default=True)
    can_cancel = models.BooleanField(default=True)
    can_refund = models.BooleanField(default=False)
    can_transfer = models.BooleanField(default=False)
    can_reprint = models.BooleanField(default=True)
    can_view_totals = models.BooleanField(default=True)

    class Meta(AbstractUser.Meta):
        constraints = [
            models.UniqueConstraint(
                Lower("email"), condition=Q(role="admin") & ~Q(email=""),
                name="unique_restaurant_admin_email",
            ),
            models.UniqueConstraint(
                Lower("email"), condition=Q(role="cashier") & ~Q(email=""),
                name="unique_cashier_email",
            ),
            models.UniqueConstraint(
                Lower("email"), condition=Q(role="waiter") & ~Q(email=""),
                name="unique_waiter_email",
            ),
            models.UniqueConstraint(
                fields=["restaurant"], condition=Q(role="admin"),
                name="one_admin_per_restaurant",
            ),
        ]


class Scheduled(models.Model):
    display_order = models.PositiveIntegerField(default=0)
    days = models.JSONField(default=list, blank=True)
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)
    visible = models.BooleanField(default=True)
    archived = models.BooleanField(default=False)
    image = models.ForeignKey(MenuImage, on_delete=models.PROTECT, null=True, blank=True)

    class Meta:
        abstract = True


class Category(Scheduled):
    restaurant = models.ForeignKey(Restaurant, on_delete=models.PROTECT)
    name = models.CharField(max_length=80)
    description = models.TextField(max_length=500, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["display_order", "name", "id"]
        constraints = [
            models.UniqueConstraint(Lower("name"), "restaurant", name="category_per_shop"),
        ]


class AddonGroup(models.Model):
    restaurant = models.ForeignKey(Restaurant, on_delete=models.PROTECT)
    name = models.CharField(max_length=80)
    required = models.BooleanField(default=False)
    multiple = models.BooleanField(default=True)
    minimum = models.PositiveSmallIntegerField(default=0)
    maximum = models.PositiveSmallIntegerField(default=1)
    allow_quantity = models.BooleanField(default=False)
    available = models.BooleanField(default=True)
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["display_order", "id"]
        constraints = [
            models.UniqueConstraint(Lower("name"), "restaurant", name="addon_group_per_shop"),
        ]


class Addon(models.Model):
    group = models.ForeignKey(AddonGroup, on_delete=models.PROTECT, related_name="options")
    name = models.CharField(max_length=80)
    price = models.DecimalField(max_digits=9, decimal_places=2, validators=[MinValueValidator(0)])
    available = models.BooleanField(default=True)
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["display_order", "id"]
        constraints = [models.UniqueConstraint(Lower("name"), "group", name="addon_in_group")]


class CurrentManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(deleted=False)


class Retirable(models.Model):
    """Keep references from closed bills without reserving a name or table number."""
    deleted = models.BooleanField(default=False, editable=False)
    objects = CurrentManager()
    all_objects = models.Manager()

    class Meta:
        abstract = True


class Product(Retirable, Scheduled):
    category_record = models.ForeignKey(Category, null=True, related_name="products", on_delete=models.PROTECT)
    addon_groups = models.ManyToManyField(AddonGroup, blank=True)
    code = models.CharField(max_length=60, blank=True)
    cost = models.DecimalField(max_digits=9, decimal_places=2, null=True, validators=[MinValueValidator(0)])
    food_type = models.CharField(max_length=12, default="unspecified",
                                 choices=[(v, v) for v in ("veg", "nonveg", "egg", "unspecified")])
    prep_minutes = models.PositiveSmallIntegerField(null=True, validators=bounds(1, 1440))
    station = models.CharField(max_length=80, null=True, editable=False)
    track_quantity = models.BooleanField(default=False)
    quantity = models.PositiveIntegerField(null=True)
    spice = models.CharField(max_length=40, blank=True)
    serving = models.CharField(max_length=80, blank=True)
    allergens = models.CharField(max_length=500, blank=True)
    recommended = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)
    restaurant = models.ForeignKey(Restaurant, on_delete=models.PROTECT)
    name = models.CharField(max_length=120)
    category = models.CharField(max_length=80)
    description = models.TextField(blank=True, max_length=1000)
    image_url = models.URLField(blank=True, max_length=500)
    price = models.DecimalField(max_digits=9, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    is_veg = models.BooleanField(default=False)
    available = models.BooleanField(default=True)

    class Meta:
        ordering = ["category", "name", "id"]
        constraints = [
            models.UniqueConstraint(fields=["restaurant", "name"], condition=Q(deleted=False), name="unique_menu_name"),
            models.CheckConstraint(condition=Q(price__gt=0), name="positive_menu_price"),
        ]

    def __str__(self):
        return self.name


class Variant(Retirable):
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="variants")
    name = models.CharField(max_length=80)
    price = models.DecimalField(max_digits=9, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    cost = models.DecimalField(max_digits=9, decimal_places=2, null=True, validators=[MinValueValidator(0)])
    available = models.BooleanField(default=True)
    is_default = models.BooleanField(default=False)
    display_order = models.PositiveIntegerField(default=0)
    quantity = models.PositiveIntegerField(null=True)

    class Meta:
        ordering = ["display_order", "id"]
        constraints = [
            models.UniqueConstraint(Lower("name"), "product", condition=Q(deleted=False), name="variant_in_product"),
            models.UniqueConstraint(fields=["product"], condition=Q(is_default=True), name="one_default_variant"),
        ]


class DiningArea(models.Model):
    class Kind(models.TextChoices):
        FLOOR = "floor", "Floor"
        AREA = "area", "Area"

    restaurant = models.ForeignKey(Restaurant, on_delete=models.CASCADE)
    kind = models.CharField(max_length=5, choices=Kind)
    name = models.CharField(max_length=80)

    class Meta:
        ordering = ["kind", "name", "id"]
        constraints = [
            models.UniqueConstraint(Lower("name"), "restaurant", "kind", name="unique_dining_area"),
        ]

    def __str__(self):
        return self.name


class DiningTable(Retirable):
    joined_to = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT,
                                  related_name="joined_tables")
    name = models.CharField(max_length=80, blank=True)
    floor_ref = models.ForeignKey(DiningArea, on_delete=models.SET_NULL, null=True, blank=True, related_name="floor_tables")
    area = models.ForeignKey(DiningArea, on_delete=models.SET_NULL, null=True, blank=True, related_name="area_tables")
    waiter = models.CharField(max_length=120, blank=True)
    state = models.CharField(max_length=20, default="available",
                             choices=[(v, v) for v in ("available", "cleaning", "reserved", "out_of_service")])
    qr_code = models.UUIDField(default=uuid4, unique=True, editable=False)
    restaurant = models.ForeignKey(Restaurant, on_delete=models.PROTECT)
    number = models.PositiveIntegerField(validators=bounds(1, 999))
    capacity = models.PositiveSmallIntegerField(validators=bounds(1, 100))
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["number"]
        constraints = [
            models.UniqueConstraint(fields=["restaurant", "number"], condition=Q(deleted=False), name="unique_dining_table"),
        ]

    def __str__(self):
        return f"{self.restaurant} / Table {self.number}"


class Seat(models.Model):
    table = models.ForeignKey(DiningTable, on_delete=models.PROTECT, related_name="seats")
    number = models.PositiveSmallIntegerField(validators=bounds(1, 100))
    code = models.UUIDField(default=uuid4, unique=True, editable=False)

    class Meta:
        ordering = ["number"]
        constraints = [
            models.UniqueConstraint(fields=["table", "number"], name="unique_table_seat"),
        ]

    def __str__(self):
        return f"{self.table} / Seat {self.number}"


class Feedback(models.Model):
    seat = models.ForeignKey(Seat, on_delete=models.PROTECT)
    visit_hash = models.CharField(max_length=64, unique=True, editable=False)
    rating = models.PositiveSmallIntegerField(validators=bounds(1, 5))
    comment = models.TextField(max_length=500, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "feedback"
        ordering = ["-updated_at", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(rating__range=(1, 5)), name="valid_feedback_rating"),
        ]

    def __str__(self):
        return f"{self.seat} · {self.rating}/5"


class Order(models.Model):
    class Status(models.TextChoices):
        OPEN = "open"
        PAID = "paid"
        CANCELLED = "cancelled"

    class Method(models.TextChoices):
        CASH = "cash"
        CARD = "card"
        UPI = "upi"

    seat = models.ForeignKey(Seat, on_delete=models.PROTECT, related_name="orders")
    visit_hash = models.CharField(max_length=64, unique=True, editable=False)
    status = models.CharField(max_length=12, choices=Status, default=Status.OPEN)
    opened_at = models.DateTimeField(auto_now_add=True)
    bill_requested_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True)
    closed_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True)
    payment_method = models.CharField(max_length=8, choices=[*Method.choices, ("mixed", "Mixed")], blank=True)
    collected = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal("0.00"))
    origin = models.ForeignKey(Seat, null=True, on_delete=models.PROTECT, related_name="+")
    paid_amount = models.DecimalField(max_digits=16, decimal_places=2, null=True)

    class Meta:
        ordering = ["-opened_at", "-id"]
        indexes = [
            models.Index(fields=["closed_at"], condition=Q(status="paid"), name="paid_order_closed_at"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["seat"], condition=Q(status="open"), name="one_open_bill_per_seat"),
            models.CheckConstraint(
                condition=(Q(status="paid", paid_amount__isnull=False, paid_amount__gt=0)
                           | (~Q(status="paid") & Q(paid_amount__isnull=True))),
                name="payment_only_for_paid_bill",
            ),
        ]

    @property
    def total(self):
        return sum(
            (item.unit_price * item.quantity
             for batch in self.rounds.all() if batch.status != Round.Status.CANCELLED
             for item in batch.items.all()),
            Decimal("0.00"),
        )


class Round(models.Model):
    class Status(models.TextChoices):
        SUBMITTED = "submitted"
        ACCEPTED = "accepted"
        PREPARING = "preparing"
        READY = "ready"
        SERVED = "served"
        CANCELLED = "cancelled"

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="rounds")
    request_id = models.UUIDField()
    reason = models.CharField(max_length=300, blank=True)
    rejected = models.BooleanField(default=False)
    cancelled_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True)
    note = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=12, choices=Status, default=Status.SUBMITTED)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["order", "request_id"], name="unique_submission"),
        ]


class LineItem(models.Model):
    variant = models.ForeignKey(Variant, on_delete=models.PROTECT, null=True)
    variant_name = models.CharField(max_length=80, blank=True)
    category = models.CharField(max_length=80, blank=True)
    base_price = models.DecimalField(max_digits=9, decimal_places=2, null=True)
    addons = models.JSONField(default=list)
    stock_tracked = models.BooleanField(default=False)
    variant_tracked = models.BooleanField(default=False)
    station = models.CharField(max_length=80, null=True, editable=False)
    prep_minutes = models.PositiveSmallIntegerField(null=True, editable=False)
    ready = models.BooleanField(null=True, editable=False)
    settled_quantity = models.PositiveSmallIntegerField(default=0)
    batch = models.ForeignKey(Round, on_delete=models.PROTECT, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.PROTECT)
    name = models.CharField(max_length=120)
    unit_price = models.DecimalField(max_digits=9, decimal_places=2)
    quantity = models.PositiveSmallIntegerField(validators=bounds(1, 99))

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=0, unit_price__gt=0), name="positive_line"),
        ]


class Collection(models.Model):
    restaurant = models.ForeignKey(Restaurant, on_delete=models.PROTECT)
    request_id = models.UUIDField()
    signature = models.CharField(max_length=64)
    receipt_details = models.JSONField(default=dict, blank=True)
    actor = models.ForeignKey(User, on_delete=models.PROTECT, null=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["restaurant", "request_id"], name="collection_once")]


class StoppedCollection(models.Model):
    """Fence a missing request against late arrival after manual reconciliation."""
    restaurant = models.ForeignKey(Restaurant, on_delete=models.PROTECT)
    request_id = models.UUIDField()
    actor = models.ForeignKey(User, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["restaurant", "request_id"], name="stop_collection_once"),
        ]


class Tender(models.Model):
    """One received payment can be allocated across several guest bills."""
    collection = models.ForeignKey(Collection, on_delete=models.PROTECT, related_name="tenders")
    restaurant = models.ForeignKey(Restaurant, on_delete=models.PROTECT)
    method = models.CharField(max_length=8, choices=Order.Method.choices)
    amount = models.DecimalField(max_digits=16, decimal_places=2)
    cash_received = models.DecimalField(max_digits=16, decimal_places=2, null=True)
    reference = models.CharField(max_length=64, blank=True)
    terminal = models.CharField(max_length=32, blank=True)
    card_type = models.CharField(max_length=6, blank=True, choices=[("debit", "Debit"), ("credit", "Credit")])

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["restaurant", "method", "reference"], condition=~Q(reference=""),
                                    name="distinct_external_payment"),
            models.CheckConstraint(condition=Q(amount__gt=0), name="positive_tender"),
            models.CheckConstraint(condition=(Q(method="cash", cash_received__isnull=False,
                                                 cash_received__gte=models.F("amount")) |
                                              (~Q(method="cash") & Q(cash_received__isnull=True))),
                                   name="cash_covers_tender"),
        ]


class Allocation(models.Model):
    tender = models.ForeignKey(Tender, on_delete=models.PROTECT, null=True, related_name="allocations")
    collection = models.ForeignKey(Collection, on_delete=models.PROTECT, related_name="allocations")
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="payments")
    method = models.CharField(max_length=8, choices=Order.Method.choices)
    amount = models.DecimalField(max_digits=16, decimal_places=2)
    items = models.JSONField(default=list)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0), name="positive_allocation")]


class BillRefund(models.Model):
    """A full return of funds already collected on one bill."""

    order = models.OneToOneField(Order, on_delete=models.PROTECT, related_name="refund")
    actor = models.ForeignKey(User, on_delete=models.PROTECT)
    operator = models.CharField(max_length=301)
    amount = models.DecimalField(max_digits=16, decimal_places=2)
    currency = models.CharField(max_length=3)
    methods = models.JSONField()
    reason = models.CharField(max_length=300)
    reference = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0), name="positive_bill_refund")]


class OrderEvent(models.Model):
    # Append-only stream key. The composite index also covers FK lookups.
    restaurant = models.ForeignKey(Restaurant, on_delete=models.PROTECT, editable=False, db_index=False)
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="events")
    batch = models.ForeignKey(Round, on_delete=models.PROTECT, null=True)
    action = models.CharField(max_length=30)
    actor = models.ForeignKey(User, on_delete=models.PROTECT, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        indexes = [models.Index(fields=["restaurant", "id"], name="event_restaurant_cursor")]
