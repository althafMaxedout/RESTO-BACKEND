from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("restaurant", "0008_restaurant_requires_location")]

    operations = [
        migrations.AddField(
            model_name="restaurant",
            name="contact_phone",
            field=models.CharField(blank=True, max_length=32),
        ),
    ]
