from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("restaurant", "0011_preserve_catalog_and_bills")]
    operations = [
        migrations.AddField(
            model_name="diningtable", name="joined_to",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name="joined_tables", to="restaurant.diningtable"),
        ),
        migrations.AlterField(
            model_name="order", name="payment_method",
            field=models.CharField(max_length=8, blank=True, choices=[
                ("cash", "Cash"), ("card", "Card"), ("upi", "Upi"), ("mixed", "Mixed"),
            ]),
        ),
    ]
