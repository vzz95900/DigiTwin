"""Lightweight cache-backed IP rate limiting decorator (zero extra dependencies)."""
from __future__ import annotations

from functools import wraps

from django.core.cache import cache
from django.http import HttpRequest, HttpResponse


def _client_ip(request: HttpRequest) -> str:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "unknown")


def rate_limit_post(*, scope: str, limit: int = 10, window_seconds: int = 300):
    """Limit POST requests per client IP within a rolling fixed window."""
    def decorator(view_func):
        @wraps(view_func)
        def wrapped(request: HttpRequest, *args, **kwargs):
            if request.method == "POST":
                ip = _client_ip(request)
                key = f"rl:{scope}:{ip}"
                count = cache.get(key, 0)
                if count >= limit:
                    return HttpResponse(
                        "Too many requests. Please wait a few minutes and try again.",
                        status=429,
                        content_type="text/plain; charset=utf-8",
                    )
                cache.set(key, count + 1, timeout=window_seconds)
            return view_func(request, *args, **kwargs)
        return wrapped
    return decorator
