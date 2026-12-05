import os
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Cliente, Pagamento, Parcela, Venda

from crediario.settings import _get_env_bool, _get_env_hosts, _get_secret_key


class TemplatePageTests(SimpleTestCase):
    def test_dashboard_is_available_at_root(self):
        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "dashboard.html")
        self.assertContains(response, "Visão geral")
        self.assertContains(response, reverse("clientes_lista"))

    def test_section_pages_render_their_templates(self):
        pages = (
            ("clientes_lista", "clientes/lista.html"),
            ("vendas_lista", "vendas/lista.html"),
            ("pagamentos_lista", "pagamentos/lista.html"),
            ("inadimplencia_lista", "inadimplencia/lista.html"),
        )

        for route_name, template_name in pages:
            with self.subTest(route=route_name):
                response = self.client.get(reverse(route_name))

                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, template_name)


class EnvironmentSettingsTests(SimpleTestCase):
    def test_secret_key_requires_a_long_non_placeholder_value(self):
        valid_secret = "aB3!" + "xY7@" * 12
        with patch.dict(os.environ, {"SECRET_KEY": valid_secret}):
            self.assertEqual(_get_secret_key(), valid_secret)

        invalid_secrets = ("", "short-secret", "django-insecure-" + "x" * 50)
        for invalid_secret in invalid_secrets:
            with self.subTest(secret_type="invalid"):
                with patch.dict(os.environ, {"SECRET_KEY": invalid_secret}):
                    with self.assertRaises(ImproperlyConfigured):
                        _get_secret_key()

    def test_debug_setting_accepts_supported_boolean_values(self):
        values = (("true", True), ("1", True), ("false", False), ("0", False))
        for value, expected in values:
            with self.subTest(value=value), patch.dict(
                os.environ, {"TEST_DEBUG": value}
            ):
                self.assertIs(_get_env_bool("TEST_DEBUG", True), expected)

    def test_debug_setting_rejects_unrecognized_values(self):
        with patch.dict(os.environ, {"TEST_DEBUG": "sometimes"}):
            with self.assertRaises(ImproperlyConfigured):
                _get_env_bool("TEST_DEBUG", False)

    def test_allowed_hosts_are_split_and_empty_values_rejected(self):
        with patch.dict(os.environ, {"TEST_HOSTS": "example.com, localhost ,, "}):
            self.assertEqual(
                _get_env_hosts("TEST_HOSTS", "127.0.0.1"),
                ["example.com", "localhost"],
            )

        with patch.dict(os.environ, {"TEST_HOSTS": " , "}):
            with self.assertRaises(ImproperlyConfigured):
                _get_env_hosts("TEST_HOSTS", "127.0.0.1")
