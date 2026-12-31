from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("restaurant", "0007_one_admin_per_restaurant")]

    operations = [
        migrations.AddField(
            model_name="restaurant",
            name="requires_location",
            field=models.BooleanField(default=True),
        ),
    ]
