from collections import Counter
from decimal import Decimal

from django.utils import timezone
from rest_framework.exceptions import ValidationError

from ..models import LineItem, Product, Variant
from ..scheduling import in_stock, local_now, shown
from ..restaurant_admin.catalog import menu_queryset


def selections(items):
    result = {}
    for item in items:
        extras = tuple(sorted((a["id"], a["quantity"]) for a in item.get("addons", [])))
        key = item["product_id"], item.get("variant_id"), extras
        if key in result or len(dict(extras)) != len(extras):
            raise ValidationError("Combine quantities for identical selections.")
        result[key] = item["quantity"]
    return result


def matches(batch, requested):
    return selections([{"product_id": item.product_id, "variant_id": item.variant_id,
                        "addons": item.addons, "quantity": item.quantity}
                       for item in batch.items.all()]) == requested


class ProductChoices:
    """Index prefetched choices once per product, scoped to this checkout transaction."""

    def __init__(self, product):
        self.variants = {variant.pk: variant for variant in product.variants.all()}
        self.groups = [group for group in product.addon_groups.all() if group.available]
        self.options = {}
        for group in self.groups:
            for option in group.options.all():
                if option.available:
                    self.options[option.pk] = (len(self.options), group, option)

    def extras_for(self, selection):
        counts = Counter()
        chosen = []
        for option_id, quantity in selection:
            if option_id not in self.options:
                raise ValidationError("An add-on is unavailable.")
            position, group, option = self.options[option_id]
            if quantity > 1 and not group.allow_quantity:
                raise ValidationError(f"Only one {option.name} is allowed.")
            counts[group.pk] += 1
            chosen.append((position, group, option, quantity))
        for group in self.groups:
            if not max(group.required, group.minimum) <= counts[group.pk] <= group.maximum:
                raise ValidationError(f"Check the selections for {group.name}.")
        # Keep receipt order independent of the order sent by the browser.
        return [
            dict(id=option.pk, name=option.name, group=group.name,
                 quantity=quantity, price=str(option.price))
            for _, group, option, quantity in sorted(chosen, key=lambda row: row[0])
        ]


def price_lines(shop, requested):
    now = local_now(shop)
    products = {p.id: p for p in menu_queryset(shop).filter(pk__in={k[0] for k in requested})}
    choices = {}
    lines, counts, changed = [], Counter(), {}
    for (pk, variant_id, extras), qty in requested.items():
        product = products.get(pk)
        if pk not in choices:
            if not product or not shown(product, now) or not in_stock(product):
                raise ValidationError({"items": "One or more products are unavailable."})
            choices[pk] = ProductChoices(product)
        counts[pk] += qty
        if counts[pk] > shop.max_quantity:
            raise ValidationError(f"Maximum {shop.max_quantity} per product per round.")
        variant = choices[pk].variants.get(variant_id)
        if (variant_id or choices[pk].variants) and (not variant or not variant.available):
            raise ValidationError("Choose an available variant.")
        addons = choices[pk].extras_for(extras)
        base = variant.price if variant else product.price
        price = base + sum(Decimal(a["price"]) * a["quantity"] for a in addons)
        if price > Decimal("9999999.99"):
            raise ValidationError("The configured price exceeds the allowed line price.")
        tracked = variant is not None and variant.quantity is not None
        for stock, enabled in [(product, product.track_quantity), (variant, tracked)]:
            if enabled:
                if stock.quantity < qty:
                    raise ValidationError(f"Insufficient stock for {stock.name}.")
                stock.quantity -= qty
                changed[stock] = stock
        lines.append(LineItem(product=product, name=product.name, category=product.category,
                              variant=variant, variant_name=variant.name if variant else "",
                              base_price=base, unit_price=price, quantity=qty, addons=addons,
                              stock_tracked=product.track_quantity, variant_tracked=tracked))
    for product in products.values():
        if product in changed or any(v in changed for v in choices[product.id].variants.values()):
            product.updated_at = timezone.now()
            changed[product] = product
    for model in (Product, Variant):
        model.objects.bulk_update([r for r in changed if isinstance(r, model)], ["quantity", "updated_at"] if model is Product else ["quantity"])
    return lines
