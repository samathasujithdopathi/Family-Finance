import json

from django.conf import settings
from django.test import SimpleTestCase, TestCase
from django.urls import reverse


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
