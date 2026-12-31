from django.contrib.admin.apps import AdminConfig


class PlatformAdminConfig(AdminConfig):
    default_site = "restaurant.main_admin.site.PlatformAdminSite"
