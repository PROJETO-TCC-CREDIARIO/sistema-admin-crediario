from django.test import SimpleTestCase
from django.urls import reverse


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
