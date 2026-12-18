from django.conf import settings
from django.test import SimpleTestCase
from django.urls import reverse


class ConfigurationTests(SimpleTestCase):
    def test_kolkata_timezone_is_configured(self):
        self.assertEqual(settings.TIME_ZONE, "Asia/Kolkata")

    def test_postgresql_database_is_configured(self):
        self.assertEqual(
            settings.DATABASES["default"]["ENGINE"],
            "django.db.backends.postgresql",
        )


class HealthTests(SimpleTestCase):
    def test_health_endpoint_returns_ok_json(self):
        response = self.client.get(reverse("health"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/json")
        self.assertJSONEqual(response.content, {"status": "ok"})

    def test_home_template_renders(self):
        response = self.client.get(reverse("home"))

        self.assertRedirects(response, reverse("login"))
