"""Extra browser protections for locally hosted assets and Stripe redirects."""
from django.utils.cache import patch_cache_control
from django.utils.deprecation import MiddlewareMixin


class BrowserSecurityMiddleware(MiddlewareMixin):
    def process_response(self, request, response):
        response.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; base-uri 'none'; object-src 'none'; "
            "frame-ancestors 'none'; img-src 'self' data:; "
            "form-action 'self' https://checkout.stripe.com https://billing.stripe.com",
        )
        response.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if (
            response.get("Content-Type", "").startswith("text/html")
            or response.has_header("Location")
            or request.path_info.startswith(("/accounts/", "/billing/", "/app/", "/admin/", "/newsletter/"))
        ):
            # Form tokens, account details and signed redirect URLs are private.
            patch_cache_control(response, private=True, no_store=True)
        return response
