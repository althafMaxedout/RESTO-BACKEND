from django.db import migrations, models
from django.db.models.functions import Lower


class Migration(migrations.Migration):
    dependencies = [("restaurant", "0004_merge_feedback_cashier_indexes")]

    operations = [
        migrations.AddConstraint(
            model_name="user",
            constraint=models.UniqueConstraint(
                Lower("email"), condition=models.Q(role="admin") & ~models.Q(email=""),
                name="unique_restaurant_admin_email",
            ),
        ),
    ]
