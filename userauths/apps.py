from django.apps import AppConfig


class UserauthsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'userauths'
    verbose_name = 'User Authentication'

    def ready(self):
        from userauths import signals  # noqa: F401
