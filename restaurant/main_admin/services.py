from django.contrib.admin.models import ADDITION, LogEntry
from django.db import IntegrityError, transaction


def provision_restaurant(form, actor):
    owner = form.build_owner()
    try:
        with transaction.atomic():
            restaurant = form.save()
            owner.restaurant = restaurant
            owner.save()
            LogEntry.objects.log_actions(
                user_id=actor.pk, queryset=[restaurant], action_flag=ADDITION,
                change_message="Created restaurant and its admin account.",
            )
    except IntegrityError:
        if not form.email_taken(owner.email):
            raise
        form.add_error("owner_email", form.duplicate_email_message)
        return None
    return owner
