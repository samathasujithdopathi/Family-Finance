import importlib
import json

from django.conf import settings
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import clear_url_caches, reverse

import config.urls


class ConfigurationTests(SimpleTestCase):
    def test_kolkata_timezone_is_configured(self):
        self.assertEqual(settings.TIME_ZONE, "Asia/Kolkata")

    def test_postgresql_database_is_configured(self):
        self.assertEqual(
            settings.DATABASES["default"]["ENGINE"],
            "django.db.backends.postgresql",
        )


class HealthAndPwaTests(SimpleTestCase):
    def test_health_endpoint_returns_ok_json(self):
        response = self.client.get(reverse("health"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/json")
        self.assertJSONEqual(response.content, {"status": "ok"})

    def test_home_template_renders(self):
        response = self.client.get(reverse("home"))

        self.assertRedirects(response, reverse("login"))

    def test_manifest_offline_and_service_worker_privacy(self):
        manifest_resp = self.client.get(reverse("manifest"))
        self.assertEqual(manifest_resp.status_code, 200)
        self.assertIn("application/manifest+json", manifest_resp["Content-Type"])
        data = json.loads(manifest_resp.content.decode("utf-8"))
        self.assertEqual(data["start_url"], "/dashboard/")
        self.assertGreaterEqual(len(data["icons"]), 2)

        offline_resp = self.client.get(reverse("offline"))
        self.assertEqual(offline_resp.status_code, 200)
        self.assertContains(offline_resp, "never caches private")

        sw_resp = self.client.get(reverse("service_worker"))
        self.assertEqual(sw_resp.status_code, 200)
        self.assertEqual(sw_resp["Service-Worker-Allowed"], "/")
        sw_body = sw_resp.content.decode("utf-8")
        self.assertIn("/static/", sw_body)
        self.assertIn("/offline/", sw_body)
        self.assertNotIn("/dashboard/", sw_body)
        self.assertNotIn("/reports/export", sw_body)


class DatabaseReadinessTests(TestCase):
    def test_health_ready_checks_postgresql(self):
        resp = self.client.get(reverse("health_ready"))
        self.assertEqual(resp.status_code, 200)
        self.assertJSONEqual(resp.content, {"status": "ok", "database": "ok"})

    @override_settings(
        SECURE_SSL_REDIRECT=True,
        SECURE_REDIRECT_EXEMPT=[r"^health(?:/ready)?/$"],
        ALLOWED_HOSTS=["vault.test.local"],
    )
    def test_health_endpoints_exempt_from_ssl_redirect_and_enforce_allowed_hosts(self):
        ok_live = self.client.get("/health/", HTTP_HOST="vault.test.local")
        self.assertEqual(ok_live.status_code, 200)

        ok_ready = self.client.get("/health/ready/", HTTP_HOST="vault.test.local")
        self.assertEqual(ok_ready.status_code, 200)

        redirected = self.client.get("/login/", HTTP_HOST="vault.test.local")
        self.assertEqual(redirected.status_code, 301)

        bad_host = self.client.get("/health/ready/", HTTP_HOST="127.0.0.1")
        self.assertEqual(bad_host.status_code, 400)


class AdminExposureTests(SimpleTestCase):
    def test_django_admin_disabled_unless_debug_and_explicitly_enabled(self):
        # Default / production settings leave Django admin completely unmounted.
        self.assertEqual(self.client.get("/admin/").status_code, 404)
        self.assertEqual(self.client.get("/admin/login/").status_code, 404)

        try:
            with override_settings(DEBUG=True, ENABLE_DJANGO_ADMIN=False):
                clear_url_caches()
                importlib.reload(config.urls)
                self.assertEqual(self.client.get("/admin/").status_code, 404)

            with override_settings(DEBUG=False, ENABLE_DJANGO_ADMIN=True):
                clear_url_caches()
                importlib.reload(config.urls)
                self.assertEqual(self.client.get("/admin/").status_code, 404)
        finally:
            clear_url_caches()
            importlib.reload(config.urls)
