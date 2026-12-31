from django.contrib.admin import AdminSite
from django.contrib.admin.forms import AdminAuthenticationForm


class PlatformLoginForm(AdminAuthenticationForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not user.is_superuser:
            raise self.get_invalid_login_error()


class PlatformAdminSite(AdminSite):
    site_header = "Platform administration"
    site_title = "Platform administration"
    index_title = "Manage restaurants"
    index_template = "admin/platform_index.html"
    login_form = PlatformLoginForm

    def has_permission(self, request):
        return super().has_permission(request) and request.user.is_superuser
