import importlib
import json
import os
import re
import subprocess
import sys
import tempfile

from django.conf import settings
from django.core.management import call_command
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


class ProductionSettingsFailClosedTests(SimpleTestCase):
    _BASE_PROD_ENV = {
        "DJANGO_SECRET_KEY": "prod-secret-key-at-least-32-chars-0123456789abcdef",
        "DJANGO_ALLOWED_HOSTS": "vault.example.org",
        "DJANGO_CSRF_TRUSTED_ORIGINS": "https://vault.example.org",
        "DJANGO_FIELD_ENCRYPTION_KEY": "dedicated-fek-prod-key-at-least-16-chars",
        "POSTGRES_DB": "family_finance",
        "POSTGRES_USER": "family_finance",
        "POSTGRES_PASSWORD": "StrongProdPgPassword!2026",
        "POSTGRES_HOST": "postgres",
        "POSTGRES_PORT": "5432",
        "BACKUP_ENCRYPTION_PASSPHRASE": "StrongProdBackupPassphrase!2026",
    }

    def _import_prod(self, overrides: dict[str, str]) -> subprocess.CompletedProcess:
        env = {**os.environ, **self._BASE_PROD_ENV, **overrides}
        return subprocess.run(
            [
                sys.executable,
                "-c",
                "import config.settings.production as p; "
                "print(p.ENABLE_DJANGO_ADMIN, p.ENFORCE_MANDATORY_MFA, "
                "p.TRUST_PROXY_IP, p.STORAGES['staticfiles']['BACKEND'])",
            ],
            cwd=str(settings.BASE_DIR),
            env=env,
            capture_output=True,
            text=True,
        )

    def test_valid_production_env_loads_hardened_settings(self):
        proc = self._import_prod({})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("False True True", proc.stdout)
        self.assertIn("ManifestStaticFilesStorage", proc.stdout)

    def test_missing_or_invalid_required_prod_vars_fail_closed(self):
        bad_cases = [
            {"DJANGO_ALLOWED_HOSTS": ""},
            {"DJANGO_ALLOWED_HOSTS": "*"},
            {"DJANGO_CSRF_TRUSTED_ORIGINS": ""},
            {"DJANGO_CSRF_TRUSTED_ORIGINS": "http://vault.example.org"},
            {"DJANGO_FIELD_ENCRYPTION_KEY": ""},
            {"DJANGO_FIELD_ENCRYPTION_KEY": "replace-with-key"},
            {"DJANGO_FIELD_ENCRYPTION_KEY": self._BASE_PROD_ENV["DJANGO_SECRET_KEY"]},
            {"DJANGO_SECRET_KEY": "replace-with-secret-at-least-32-chars"},
            {"DJANGO_SECRET_KEY": "short"},
            {"POSTGRES_PASSWORD": ""},
            {"POSTGRES_PASSWORD": "replace-with-pg-password"},
            {"BACKUP_ENCRYPTION_PASSPHRASE": ""},
            {"BACKUP_ENCRYPTION_PASSPHRASE": "replace-with-backup"},
        ]
        for case in bad_cases:
            proc = self._import_prod(case)
            self.assertNotEqual(proc.returncode, 0, f"Expected fail for {case}")
            self.assertIn("ImproperlyConfigured", proc.stderr)


class StaticAndPwaVersioningTests(SimpleTestCase):
    def test_service_worker_cache_name_hashed_and_excludes_private_data(self):
        resp = self.client.get(reverse("service_worker"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Cache-Control"], "no-cache")
        body = resp.content.decode("utf-8")
        self.assertRegex(body, r'const CACHE_NAME = "ffv-shell-[0-9a-f]{12}";')
        self.assertNotIn("/dashboard/", body)
        self.assertNotIn("/expenses/", body)
        self.assertNotIn("/reports/", body)

    def test_manifest_static_files_storage_updates_sw_urls_and_cache_hash(self):
        with tempfile.TemporaryDirectory() as tmp_static:
            with override_settings(
                STATIC_ROOT=tmp_static,
                STORAGES={
                    "default": {
                        "BACKEND": "django.core.files.storage.FileSystemStorage"
                    },
                    "staticfiles": {
                        "BACKEND": (
                            "django.contrib.staticfiles.storage."
                            "ManifestStaticFilesStorage"
                        )
                    },
                },
            ):
                call_command("collectstatic", "--noinput", "--clear", verbosity=0)
                sw_resp = self.client.get(reverse("service_worker"))
                self.assertEqual(sw_resp.status_code, 200)
                body = sw_resp.content.decode("utf-8")
                self.assertRegex(body, r"/static/css/app\.[0-9a-f]+\.css")
                self.assertTrue(re.search(r"/static/js/app\.[0-9a-f]+\.js", body))
