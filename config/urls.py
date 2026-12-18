"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

import json

from django.conf import settings
from django.contrib import admin
from django.db import connection
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.urls import include, path
from django.views.generic import RedirectView


def health(request):
    return JsonResponse({"status": "ok"})


def health_ready(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        return JsonResponse({"status": "error", "database": "unavailable"}, status=503)
    return JsonResponse({"status": "ok", "database": "ok"})


def manifest_view(request):
    manifest = {
        "name": "Family Finance Vault",
        "short_name": "Family Finance",
        "start_url": "/dashboard/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#f5f7fa",
        "theme_color": "#172b4d",
        "icons": [
            {
                "src": static("icons/icon-192.png"),
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any maskable",
            },
            {
                "src": static("icons/icon-512.png"),
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any maskable",
            },
        ],
    }
    return HttpResponse(
        json.dumps(manifest),
        content_type="application/manifest+json; charset=utf-8",
    )


def offline_view(request):
    return render(request, "offline.html")


def service_worker_view(request):
    assets = json.dumps(
        [
            static("css/app.css"),
            static("js/app.js"),
            static("icons/icon-192.png"),
            static("icons/icon-512.png"),
            "/offline/",
        ]
    )
    sw_code = f"""const CACHE_NAME = "ffv-shell-v2";
const SHELL_ASSETS = {assets};

self.addEventListener("install", (event) => {{
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_ASSETS))
  );
  self.skipWaiting();
}});

self.addEventListener("activate", (event) => {{
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys.filter((key) => key !== CACHE_NAME).map((key) => caches.delete(key))
      )
    )
  );
  self.clients.claim();
}});

self.addEventListener("fetch", (event) => {{
  const req = event.request;
  if (req.method !== "GET") {{
    return;
  }}
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) {{
    return;
  }}
  if (url.pathname.startsWith("/static/") || url.pathname === "/offline/") {{
    event.respondWith(
      caches.match(req).then((cached) => cached || fetch(req))
    );
    return;
  }}
  if (req.mode === "navigate") {{
    event.respondWith(
      fetch(req).catch(() => caches.match("/offline/"))
    );
  }}
}});
"""
    response = HttpResponse(
        sw_code, content_type="application/javascript; charset=utf-8"
    )
    response["Cache-Control"] = "no-cache"
    response["Service-Worker-Allowed"] = "/"
    return response


urlpatterns = [
    path("health/", health, name="health"),
    path("health/ready/", health_ready, name="health_ready"),
    path("manifest.webmanifest", manifest_view, name="manifest"),
    path("sw.js", service_worker_view, name="service_worker"),
    path("offline/", offline_view, name="offline"),
    path("", RedirectView.as_view(pattern_name="login"), name="home"),
    path("", include("accounts.urls")),
    path("finance/", include("finance_accounts.urls")),
    path("income/", include("income.urls")),
    path("expenses/", include("expenses.urls")),
    path("loans/", include("loans.urls")),
    path("cards/", include("cards.urls")),
    path("investments/", include("investments.urls")),
    path("reports/", include("reports.urls")),
]

if settings.DEBUG and getattr(settings, "ENABLE_DJANGO_ADMIN", False):
    urlpatterns += [
        path("admin/login/", RedirectView.as_view(pattern_name="login")),
        path("admin/", admin.site.urls),
    ]
