from django.contrib import admin

from .models import Organization, OrganizationFeature, RegistrationRequest


class OrganizationFeatureInline(admin.TabularInline):
    model = OrganizationFeature
    extra = 0
    fields = ['feature', 'enabled', 'note']


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ['code', 'name_zh', 'name_ja', 'business_type', 'active']
    fields = ['code', 'name_zh', 'name_ja', 'business_type', 'logo_url', 'active']
    inlines = [OrganizationFeatureInline]


@admin.register(OrganizationFeature)
class OrganizationFeatureAdmin(admin.ModelAdmin):
    list_display = ['organization', 'feature', 'enabled', 'updated_at']
    list_filter = ['enabled', 'feature']
    list_editable = ['enabled']


@admin.register(RegistrationRequest)
class RegistrationRequestAdmin(admin.ModelAdmin):
    list_display = ['requested_account', 'store_name_ja', 'business_type', 'contact_name', 'status', 'created_at']
    list_filter = ['status', 'business_type']
    exclude = ['password_hash']
    readonly_fields = ['created_at', 'updated_at', 'reviewed_at']
