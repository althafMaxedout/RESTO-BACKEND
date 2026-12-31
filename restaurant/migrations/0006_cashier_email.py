from django.db import migrations, models
from django.db.models.functions import Lower


class Migration(migrations.Migration):
    dependencies = [("restaurant", "0005_restaurant_admin_email")]

    operations = [
        migrations.AddConstraint(
            model_name="user",
            constraint=models.UniqueConstraint(
                Lower("email"), condition=models.Q(role="cashier") & ~models.Q(email=""),
                name="unique_cashier_email",
            ),
        ),
    ]
