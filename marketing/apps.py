from django.apps import AppConfig


class MarketingConfig(AppConfig):
    name = "marketing"

    def ready(self):
        from . import signals  # noqa: F401
