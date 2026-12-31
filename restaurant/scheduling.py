from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone


def local_now(shop):
    return timezone.localtime(timezone.now(), ZoneInfo(shop.time_zone))


def scheduled(entry, now):
    clock = now.time()
    start, end = entry.start_time, entry.end_time
    day = now.weekday()
    if start and end:
        if start > end:
            if end <= clock < start:
                return False
            if clock < end:
                day = (day - 1) % 7
        elif not start <= clock < end:
            return False
    return not entry.days or day in entry.days


def open_hours(shop, now):
    if not shop.automatic_hours:
        return True
    if now.date().isoformat() in shop.holidays:
        return False
    # Each weekday may have multiple service periods separated by breaks.
    for period in shop.hours:
        day = now.date() - timedelta(days=(now.weekday() - period["day"]) % 7)
        if day.isoformat() in shop.holidays:
            continue
        start, end = [datetime.fromisoformat(f"{day}T{period[key]}") for key in ("start", "end")]
        if end <= start:
            end += timedelta(days=1)
        if start <= now.replace(tzinfo=None) < end:
            return True
    return False


def accepting(shop, additional=False):
    enabled = shop.accepting_orders
    if additional and shop.allow_additional is not None:
        enabled = shop.allow_additional
    return enabled and open_hours(shop, local_now(shop))


def shown(product, now):
    category = product.category_record
    return (product.visible and not product.archived and scheduled(product, now)
            and (not category or (category.active and category.visible and not category.archived
                                  and scheduled(category, now))))


def stock_issue(product):
    """Return the first ordering restriction, independently of menu visibility."""
    if not product.available:
        return "manual"
    if product.track_quantity and not product.quantity:
        return "product_stock"
    variants = list(product.variants.all())
    if variants:
        enabled = [v for v in variants if v.available]
        if not enabled:
            return "variants_disabled"
        # A blank variant quantity is unlimited, even when another variant ran out.
        if all(v.quantity == 0 for v in enabled):
            return "variant_stock"
    for group in product.addon_groups.all():
        if group.available and sum(o.available for o in group.options.all()) < max(group.required, group.minimum):
            return "required_addons"
    return ""


def in_stock(product):
    return not stock_issue(product)
