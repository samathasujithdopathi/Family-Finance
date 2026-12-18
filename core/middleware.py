from django.conf import settings


class SecurityHeadersAndNoStoreMiddleware:
    """Apply strict CSP and prevent browser/SW caching of private responses."""

    STATIC_PREFIXES = (
        "/static/",
        "/manifest.webmanifest",
        "/sw.js",
        "/offline/",
        "/health/",
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        if "Content-Security-Policy" not in response:
            response["Content-Security-Policy"] = getattr(
                settings,
                "CONTENT_SECURITY_POLICY",
                (
                    "default-src 'self'; "
                    "script-src 'self'; "
                    "style-src 'self'; "
                    "img-src 'self' data:; "
                    "connect-src 'self'; "
                    "font-src 'self'; "
                    "form-action 'self'; "
                    "frame-ancestors 'none'; "
                    "base-uri 'self'; "
                    "object-src 'none'"
                ),
            )
        response.setdefault(
            "Permissions-Policy", "geolocation=(), microphone=(), camera=()"
        )
        response.setdefault("X-Content-Type-Options", "nosniff")

        is_public_shell = any(
            request.path.startswith(prefix) for prefix in self.STATIC_PREFIXES
        )
        if not is_public_shell and (
            getattr(request, "user", None) is not None
            and request.user.is_authenticated
            or request.path.startswith(("/login", "/password", "/mfa", "/admin"))
        ):
            response["Cache-Control"] = "no-store, private, max-age=0"
            response["Pragma"] = "no-cache"

        return response
