"""Keep existing notification IDs intact when adding the restaurant index key."""

import django.db.models.deletion
from django.db import migrations, models


def fill_restaurant(apps, schema_editor):
    alias = schema_editor.connection.alias
    event = apps.get_model("restaurant", "OrderEvent")
    order = apps.get_model("restaurant", "Order")
    shop = (
        order.objects.using(alias)
        .filter(pk=models.OuterRef("order_id"))
        .order_by()
        .values("seat__table__restaurant_id")[:1]
    )
    event.objects.using(alias).filter(restaurant_id=None).update(
        restaurant_id=models.Subquery(shop)
    )


class Migration(migrations.Migration):
    dependencies = [("restaurant", "0001_initial")]
    operations = [
        migrations.AddField(
            model_name="orderevent",
            name="restaurant",
            field=models.ForeignKey(
                to="restaurant.restaurant",
                null=True,
                editable=False,
                db_index=False,
                on_delete=django.db.models.deletion.PROTECT,
            ),
        ),
        migrations.RunPython(fill_restaurant, migrations.RunPython.noop),
    ]
