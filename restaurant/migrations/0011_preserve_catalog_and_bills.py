from uuid import uuid4

from django.db import migrations
from django.db.models import F


def backfill(apps, schema_editor):
    def rows(name):
        return apps.get_model("restaurant", name).objects.using(schema_editor.connection.alias)

    categories = {}
    for product in rows("Product").order_by("pk").iterator(chunk_size=500):
        name = " ".join(product.category.split()) or "Uncategorized"
        key = product.restaurant_id, name.casefold()
        if key not in categories:
            categories[key] = rows("Category").create(restaurant_id=product.restaurant_id, name=name)
        category = categories[key]
        rows("Product").filter(pk=product.pk).update(
            category_record=category, category=category.name, visible=product.available,
            food_type="veg" if product.is_veg else "nonveg",
        )
        rows("LineItem").filter(product_id=product.pk).update(category=category.name, base_price=F("unit_price"))

    rows("Order").update(origin_id=F("seat_id"))
    for order in rows("Order").filter(status="paid").select_related("seat__table").iterator(chunk_size=500):
        collection = rows("Collection").create(
            restaurant_id=order.seat.table.restaurant_id, request_id=uuid4(), signature="legacy",
            created_at=order.closed_at or order.opened_at, actor_id=order.closed_by_id,
        )
        rows("Allocation").create(collection=collection, order=order, amount=order.paid_amount,
                                  method=order.payment_method)
        rows("Order").filter(pk=order.pk).update(collected=order.paid_amount)
    for table in rows("DiningTable").all().iterator():
        rows("DiningTable").filter(pk=table.pk).update(qr_code=uuid4())


class Migration(migrations.Migration):
    dependencies = [("restaurant", "0010_operations")]
    operations = [migrations.RunPython(backfill)]
