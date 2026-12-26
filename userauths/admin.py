from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin

from plugin.image_upload import SafeImageAdminMixin
from userauths import forms as userauths_forms
from userauths import models as userauths_models

class UserAdmin(DjangoUserAdmin):
    form = userauths_forms.AdminUserChangeForm
    add_form = userauths_forms.AdminUserCreationForm
    list_display = ['email', 'username', 'is_staff', 'is_active']
    search_fields = ['email', 'username', 'first_name', 'last_name']
    ordering = ['email']
    fieldsets = [
        (None, {'fields': ['email', 'username', 'password']}),
        *DjangoUserAdmin.fieldsets[1:],
    ]
    # Bỏ email khỏi nhóm "Personal info" vì đã có ở nhóm đầu.
    fieldsets[1] = ('Personal info', {'fields': ['first_name', 'last_name']})
    add_fieldsets = [
        (None, {'classes': ['wide'], 'fields': ['email', 'username', 'password1', 'password2']}),
    ]

class ProfileAdmin(SafeImageAdminMixin, admin.ModelAdmin):
    list_display = ['user', 'full_name']

class ContactMessageAdmin(admin.ModelAdmin):
    list_display = ['full_name', 'email', 'subject', 'date']

admin.site.register(userauths_models.User, UserAdmin)
admin.site.register(userauths_models.Profile, ProfileAdmin)
admin.site.register(userauths_models.ContactMessage, ContactMessageAdmin)
