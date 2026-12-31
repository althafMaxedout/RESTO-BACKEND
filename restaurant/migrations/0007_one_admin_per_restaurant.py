from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("restaurant", "0006_cashier_email")]

    operations = [
        migrations.AddConstraint(
            model_name="user",
            constraint=models.UniqueConstraint(
                fields=["restaurant"], condition=models.Q(role="admin"),
                name="one_admin_per_restaurant",
            ),
        ),
    ]
