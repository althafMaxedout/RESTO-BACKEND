import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("restaurant", "0002_event_restaurant"),
    ]
    operations = [
        migrations.AlterField(
            model_name="orderevent",
            name="restaurant",
            field=models.ForeignKey(
                to="restaurant.restaurant",
                editable=False,
                db_index=False,
                on_delete=django.db.models.deletion.PROTECT,
            ),
        ),
        migrations.AddIndex(
            model_name="orderevent",
            index=models.Index(fields=["restaurant", "id"], name="event_restaurant_cursor"),
        ),
        migrations.AddIndex(
            model_name="order",
            index=models.Index(
                fields=["closed_at"], condition=models.Q(status="paid"), name="paid_order_closed_at"
            ),
        ),
    ]
