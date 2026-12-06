from datetime import date, timedelta
from decimal import Decimal
import os
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import connection
from django.db.models.deletion import ProtectedError
from django.test import Client, SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Cliente, Pagamento, Parcela, Venda

from crediario.settings import (
    _get_env_bool,
    _get_env_hosts,
    _get_env_int,
    _get_secret_key,
)


class AuthenticatedTestCase(TestCase):
    def setUp(self):
        super().setUp()
        self.user = get_user_model().objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="test-password",
        )
        self.client.force_login(self.user)


class TemplatePageTests(AuthenticatedTestCase):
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


class DashboardMetricsTests(AuthenticatedTestCase):
    def test_dashboard_shows_zero_counts_when_there_are_no_records(self):
        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["metrics"],
            {
                "client_count": 0,
                "receivable_total": Decimal("0.00"),
                "payments_total": Decimal("0.00"),
                "overdue_clients": 0,
            },
        )
        self.assertContains(
            response,
            '<strong class="metric-value">0</strong>',
            count=2,
        )
        self.assertEqual(response.context["movements"], [])

    def test_dashboard_uses_real_balances_payments_clients_and_movements(self):
        hoje = timezone.localdate()
        cliente = Cliente.objects.create(nome="Cliente inadimplente")
        venda = Venda.objects.create(
            cliente=cliente,
            data_venda=hoje - timedelta(days=60),
            valor_total=Decimal("60.00"),
            quantidade_parcelas=2,
            primeiro_vencimento=hoje - timedelta(days=60),
        )
        parcela = venda.parcelas.get(numero=1)
        Pagamento.objects.create(
            parcela=parcela,
            valor=Decimal("10.00"),
            data_pagamento=hoje,
        )
        pagamento_cancelado = Pagamento.objects.create(
            parcela=parcela,
            valor=Decimal("5.00"),
            data_pagamento=hoje,
        )
        pagamento_cancelado.cancelar("Lançamento duplicado")

        cliente_inativo = Cliente.objects.create(nome="Cliente inativo")
        cliente_inativo_venda = Venda.objects.create(
            cliente=cliente_inativo,
            data_venda=hoje - timedelta(days=2),
            valor_total=Decimal("20.00"),
            quantidade_parcelas=1,
            primeiro_vencimento=hoje - timedelta(days=1),
        )
        cliente_inativo.ativo = False
        cliente_inativo.save(update_fields={"ativo"})
        Cliente.objects.create(nome="Cliente sem movimentação")

        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["metrics"],
            {
                "client_count": 3,
                "receivable_total": Decimal("70.00"),
                "payments_total": Decimal("10.00"),
                "overdue_clients": 2,
            },
        )
        movements = response.context["movements"]
        self.assertEqual(len(movements), 4)
        self.assertEqual(
            {movement["client_name"] for movement in movements},
            {"Cliente inadimplente", "Cliente inativo"},
        )
        self.assertTrue(
            any(
                movement["kind"] == "pagamento"
                and movement["status"] == "Cancelado"
                for movement in movements
            )
        )
        self.assertTrue(
            any(
                movement["kind"] == "venda"
                and movement["amount"] == Decimal("20.00")
                and movement["client_name"] == cliente_inativo_venda.cliente.nome
                for movement in movements
            )
        )


class AuthenticationProtectionTests(TestCase):
    def test_login_page_authenticates_users(self):
        user = get_user_model().objects.create_user(
            username="gestor",
            password="test-password",
        )
        response = self.client.get(reverse("login"))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "registration/login.html")
        self.assertContains(response, 'name="csrfmiddlewaretoken"')

        response = self.client.post(
            reverse("login"),
            {"username": "gestor", "password": "test-password"},
        )

        self.assertRedirects(response, reverse("dashboard"))
        self.assertIn("_auth_user_id", self.client.session)
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 200)

    def test_all_business_pages_redirect_anonymous_users_to_login(self):
        hoje = timezone.localdate()
        cliente = Cliente.objects.create(nome="Cliente protegido")
        venda = Venda.objects.create(
            cliente=cliente,
            data_venda=hoje,
            valor_total=Decimal("10.00"),
            quantidade_parcelas=1,
            primeiro_vencimento=hoje,
        )
        paginas = (
            reverse("dashboard"),
            reverse("clientes_lista"),
            reverse("cliente_criar"),
            reverse("cliente_detalhes", args=(cliente.pk,)),
            reverse("cliente_editar", args=(cliente.pk,)),
            reverse("cliente_excluir", args=(cliente.pk,)),
            reverse("vendas_lista"),
            reverse("venda_criar"),
            reverse("venda_detalhes", args=(venda.pk,)),
            reverse("pagamentos_lista"),
            reverse("pagamento_criar"),
            reverse("inadimplencia_lista"),
        )

        for pagina in paginas:
            with self.subTest(pagina=pagina):
                response = self.client.get(pagina)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response.url, f'{reverse("login")}?next={pagina}')

    def test_logged_in_user_without_permissions_cannot_modify_records(self):
        hoje = timezone.localdate()
        cliente = Cliente.objects.create(nome="Cliente protegido")
        venda = Venda.objects.create(
            cliente=cliente,
            data_venda=hoje,
            valor_total=Decimal("10.00"),
            quantidade_parcelas=1,
            primeiro_vencimento=hoje,
        )
        user = get_user_model().objects.create_user(
            username="leitor",
            password="test-password",
        )
        self.client.force_login(user)

        self.assertEqual(
            self.client.get(reverse("clientes_lista")).status_code,
            200,
        )
        response = self.client.get(reverse("admin:index"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse("admin:login")))

        operacoes = (
            ("cliente_criar", (), {"nome": "Novo cliente"}),
            ("cliente_editar", (cliente.pk,), {"nome": "Nome alterado"}),
            ("cliente_excluir", (cliente.pk,), {}),
            ("venda_criar", (), {}),
            ("pagamento_criar", (), {}),
        )
        for nome_rota, argumentos, dados in operacoes:
            with self.subTest(operacao=nome_rota):
                response = self.client.post(
                    reverse(nome_rota, args=argumentos),
                    dados,
                )
                self.assertEqual(response.status_code, 403)

        cliente.refresh_from_db()
        self.assertEqual(cliente.nome, "Cliente protegido")
        self.assertEqual(Cliente.objects.count(), 1)
        self.assertEqual(Venda.objects.count(), 1)
        self.assertEqual(Pagamento.objects.count(), 0)

    def test_explicit_model_permissions_allow_customer_changes_and_deletion(self):
        cliente = Cliente.objects.create(nome="Cliente autorizado")
        user = get_user_model().objects.create_user(
            username="operador",
            password="test-password",
        )
        permissoes = Permission.objects.filter(
            content_type__app_label="core",
            codename__in=("change_cliente", "delete_cliente"),
        )
        user.user_permissions.add(*permissoes)
        self.client.force_login(user)

        response = self.client.post(
            reverse("cliente_editar", args=(cliente.pk,)),
            {"nome": "Cliente atualizado", "telefone": "", "endereco": ""},
        )
        self.assertRedirects(
            response,
            reverse("cliente_detalhes", args=(cliente.pk,)),
        )
        cliente.refresh_from_db()
        self.assertEqual(cliente.nome, "Cliente atualizado")

        response = self.client.post(
            reverse("cliente_excluir", args=(cliente.pk,)),
        )
        self.assertRedirects(response, reverse("clientes_lista"))
        self.assertFalse(Cliente.objects.filter(pk=cliente.pk).exists())

    def test_logout_requires_csrf_and_ends_the_session(self):
        user = get_user_model().objects.create_user(
            username="gestor",
            password="test-password",
        )
        client = Client(enforce_csrf_checks=True)
        client.force_login(user)

        response = client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertEqual(client.get(reverse("logout")).status_code, 405)
        self.assertEqual(client.post(reverse("logout")).status_code, 403)

        csrf_token = client.cookies["csrftoken"].value
        response = client.post(
            reverse("logout"),
            HTTP_X_CSRFTOKEN=csrf_token,
        )
        self.assertRedirects(response, reverse("login"))

        response = client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse("login")))

    def test_business_forms_reject_posts_without_csrf_tokens(self):
        user = get_user_model().objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="test-password",
        )
        client = Client(enforce_csrf_checks=True)
        client.force_login(user)

        response = client.get(reverse("cliente_criar"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="csrfmiddlewaretoken"')

        response = client.post(
            reverse("cliente_criar"),
            {"nome": "Cliente sem CSRF"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Cliente.objects.count(), 0)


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

    def test_integer_settings_reject_invalid_or_negative_values(self):
        with patch.dict(os.environ, {"TEST_SECONDS": "3600"}):
            self.assertEqual(_get_env_int("TEST_SECONDS", 0), 3600)

        for value in ("invalid", "-1"):
            with self.subTest(value=value), patch.dict(
                os.environ, {"TEST_SECONDS": value}
            ):
                with self.assertRaises(ImproperlyConfigured):
                    _get_env_int("TEST_SECONDS", 0)

    def test_allowed_hosts_are_split_and_empty_values_rejected(self):
        with patch.dict(os.environ, {"TEST_HOSTS": "example.com, localhost ,, "}):
            self.assertEqual(
                _get_env_hosts("TEST_HOSTS", "127.0.0.1"),
                ["example.com", "localhost"],
            )


class CreditoModelTests(TestCase):
    def setUp(self):
        self.cliente = Cliente.objects.create(
            nome="Cliente de teste",
            telefone="11999990000",
            endereco="Rua de teste",
        )

    def criar_venda(
        self,
        valor=Decimal("100.00"),
        quantidade=3,
        data_venda=None,
        primeiro_vencimento=None,
        cliente=None,
    ):
        data_venda = data_venda or timezone.localdate()
        primeiro_vencimento = primeiro_vencimento or data_venda
        return Venda.objects.create(
            cliente=cliente or self.cliente,
            data_venda=data_venda,
            valor_total=valor,
            quantidade_parcelas=quantidade,
            primeiro_vencimento=primeiro_vencimento,
        )

    def test_venda_gera_parcelas_com_arredondamento_e_vencimento_mensal(self):
        venda = self.criar_venda(
            data_venda=date(2025, 1, 1),
            primeiro_vencimento=date(2025, 1, 31),
        )

        parcelas = list(venda.parcelas.all())

        self.assertEqual(
            [parcela.valor_original for parcela in parcelas],
            [Decimal("33.33"), Decimal("33.33"), Decimal("33.34")],
        )
        self.assertEqual(
            [parcela.vencimento for parcela in parcelas],
            [date(2025, 1, 31), date(2025, 2, 28), date(2025, 3, 31)],
        )
        self.assertEqual(
            sum((parcela.valor_original for parcela in parcelas), Decimal("0.00")),
            venda.valor_total,
        )

    def test_invalid_foreign_keys_raise_validation_errors(self):
        parcela = Parcela(
            venda_id=999999,
            numero=1,
            valor_original=Decimal("1.00"),
            vencimento=timezone.localdate(),
        )
        with self.assertRaises(ValidationError):
            parcela.full_clean()

        pagamento = Pagamento(
            parcela_id=999999,
            valor=Decimal("1.00"),
        )
        with self.assertRaises(ValidationError):
            pagamento.full_clean()

    def test_pagamento_parcial_calcula_saldo_e_rejeita_excesso(self):
        hoje = timezone.localdate()
        venda = self.criar_venda(
            valor=Decimal("10.00"),
            quantidade=1,
            data_venda=hoje,
            primeiro_vencimento=hoje,
        )
        parcela = venda.parcelas.get()

        Pagamento.objects.create(
            parcela=parcela,
            valor=Decimal("4.00"),
        )

        parcela.refresh_from_db()
        self.assertEqual(parcela.total_pago, Decimal("4.00"))
        self.assertEqual(parcela.saldo, Decimal("6.00"))
        self.assertEqual(parcela.situacao, Parcela.SITUACAO_PARCIAL)
        self.assertEqual(venda.saldo_total, Decimal("6.00"))
        self.assertEqual(venda.situacao, "parcial")

        with self.assertRaises(ValidationError):
            Pagamento.objects.create(
                parcela=parcela,
                valor=Decimal("6.01"),
            )

        Pagamento.objects.create(
            parcela=parcela,
            valor=Decimal("6.00"),
        )
        self.assertEqual(parcela.situacao, Parcela.SITUACAO_PAGA)
        self.assertEqual(venda.situacao, "quitada")

    def test_pagamento_com_data_futura_e_rejeitado(self):
        hoje = timezone.localdate()
        venda = self.criar_venda(
            valor=Decimal("10.00"),
            quantidade=1,
            data_venda=hoje,
            primeiro_vencimento=hoje,
        )

        with self.assertRaises(ValidationError):
            Pagamento.objects.create(
                parcela=venda.parcelas.get(),
                valor=Decimal("1.00"),
                data_pagamento=hoje + timedelta(days=1),
            )

    def test_parcela_vencendo_hoje_nao_esta_atrasada_e_parcial_vencida_sim(self):
        hoje = timezone.localdate()
        venda = self.criar_venda(
            valor=Decimal("10.00"),
            quantidade=1,
            data_venda=hoje,
            primeiro_vencimento=hoje,
        )
        parcela = venda.parcelas.get()
        self.assertEqual(parcela.situacao, Parcela.SITUACAO_PENDENTE)

        Pagamento.objects.create(
            parcela=parcela,
            valor=Decimal("2.00"),
        )
        with patch(
            "core.models.timezone.localdate",
            return_value=hoje + timedelta(days=1),
        ):
            self.assertEqual(parcela.situacao, Parcela.SITUACAO_VENCIDA)

    def test_cancelamento_preserva_pagamento_e_reabre_saldo(self):
        hoje = timezone.localdate()
        venda = self.criar_venda(
            valor=Decimal("10.00"),
            quantidade=1,
            data_venda=hoje,
            primeiro_vencimento=hoje,
        )
        parcela = venda.parcelas.get()
        pagamento = Pagamento.objects.create(
            parcela=parcela,
            valor=Decimal("4.00"),
        )

        with self.assertRaises(ValidationError):
            pagamento.cancelar("   ")
        pagamento.cancelar("Valor lançado incorretamente")

        pagamento.refresh_from_db()
        parcela.refresh_from_db()
        self.assertEqual(pagamento.status, Pagamento.STATUS_CANCELADO)
        self.assertTrue(pagamento.cancelado_em)
        self.assertEqual(pagamento.motivo_cancelamento, "Valor lançado incorretamente")
        self.assertEqual(parcela.total_pago, Decimal("0.00"))
        self.assertEqual(parcela.saldo, Decimal("10.00"))
        self.assertEqual(Pagamento.objects.count(), 1)

        with self.assertRaises(ProtectedError):
            pagamento.delete()
        with self.assertRaises(ProtectedError):
            Pagamento.objects.filter(pk=pagamento.pk).delete()
        with self.assertRaises(ValidationError):
            pagamento.cancelar("Segundo cancelamento")

    def test_cliente_com_venda_e_desativado_em_vez_de_excluido(self):
        venda = self.criar_venda()

        self.cliente.delete()

        self.cliente.refresh_from_db()
        self.assertFalse(self.cliente.ativo)
        self.assertTrue(Venda.objects.filter(pk=venda.pk).exists())
        with self.assertRaises(ValidationError):
            self.criar_venda(cliente=self.cliente)

    def test_venda_nao_pode_ser_excluida_e_plano_so_edita_sem_pagamentos(self):
        hoje = timezone.localdate()
        venda = self.criar_venda(
            valor=Decimal("10.00"),
            quantidade=2,
            data_venda=hoje,
            primeiro_vencimento=hoje,
        )
        venda.valor_total = Decimal("15.00")
        venda.quantidade_parcelas = 3
        venda.save()
        self.assertEqual(venda.parcelas.count(), 3)
        self.assertEqual(venda.saldo_total, Decimal("15.00"))

        Pagamento.objects.create(
            parcela=venda.parcelas.first(),
            valor=Decimal("1.00"),
        )
        venda.valor_total = Decimal("16.00")
        with self.assertRaises(ValidationError):
            venda.save()

        with self.assertRaises(ProtectedError):
            venda.delete()
        with self.assertRaises(ProtectedError):
            Venda.objects.filter(pk=venda.pk).delete()

    def test_pagamento_cancelado_tambem_impede_alterar_plano_da_venda(self):
        hoje = timezone.localdate()
        venda = self.criar_venda(
            valor=Decimal("10.00"),
            quantidade=1,
            data_venda=hoje,
            primeiro_vencimento=hoje,
        )
        pagamento = Pagamento.objects.create(
            parcela=venda.parcelas.get(),
            valor=Decimal("1.00"),
        )
        pagamento.cancelar("Correção")

        venda.valor_total = Decimal("12.00")
        with self.assertRaises(ValidationError):
            venda.save()


class CreditoMigrationSchemaTests(TestCase):
    def test_tabelas_e_relacionamentos_financeiros_existam_no_banco(self):
        models = (Cliente, Venda, Parcela, Pagamento)
        tables = set(connection.introspection.table_names())

        self.assertTrue({model._meta.db_table for model in models}.issubset(tables))

        relationships = (
            (Venda, "cliente", Cliente),
            (Parcela, "venda", Venda),
            (Pagamento, "parcela", Parcela),
        )
        with connection.cursor() as cursor:
            for model, field_name, related_model in relationships:
                field = model._meta.get_field(field_name)
                constraints = connection.introspection.get_constraints(
                    cursor,
                    model._meta.db_table,
                )
                expected_foreign_key = (
                    related_model._meta.db_table,
                    related_model._meta.pk.column,
                )

                self.assertTrue(
                    any(
                        constraint.get("columns") == [field.column]
                        and constraint.get("foreign_key") == expected_foreign_key
                        for constraint in constraints.values()
                    ),
                    f"Chave estrangeira ausente: {model.__name__}.{field_name}",
                )


class ClienteViewsTests(AuthenticatedTestCase):
    def criar_venda(self, cliente):
        hoje = timezone.localdate()
        return Venda.objects.create(
            cliente=cliente,
            data_venda=hoje,
            valor_total=Decimal("10.00"),
            quantidade_parcelas=1,
            primeiro_vencimento=hoje,
        )

    def test_cadastro_persiste_cliente_e_exibe_mensagem(self):
        response = self.client.post(
            reverse("cliente_criar"),
            {
                "nome": "  Ana Silva  ",
                "telefone": "  11987654321 ",
                "endereco": " Rua Central, 10 ",
            },
            follow=True,
        )

        self.assertRedirects(response, reverse("clientes_lista"))
        cliente = Cliente.objects.get()
        self.assertEqual(cliente.nome, "Ana Silva")
        self.assertEqual(cliente.telefone, "11987654321")
        self.assertEqual(cliente.endereco, "Rua Central, 10")
        self.assertContains(response, "cadastrado com sucesso")

    def test_formulario_rejeita_nome_vazio_sem_salvar(self):
        response = self.client.post(
            reverse("cliente_criar"),
            {"nome": "   ", "telefone": "", "endereco": ""},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Cliente.objects.count(), 0)
        self.assertContains(response, "Informe o nome do cliente.")
        self.assertContains(response, "Não foi possível cadastrar o cliente.")

    def test_lista_pesquisa_por_nome_telefone_e_endereco_e_mostra_inativos(self):
        ativo = Cliente.objects.create(
            nome="Ana Silva",
            telefone="11911112222",
            endereco="Rua das Flores",
        )
        inativo = Cliente.objects.create(
            nome="Bruno Souza",
            telefone="11933334444",
            endereco="Avenida Central",
            ativo=False,
        )

        buscas = {
            "Ana": (ativo.nome, inativo.nome),
            "33334444": (inativo.nome, ativo.nome),
            "Central": (inativo.nome, ativo.nome),
        }
        for termo, (esperado, ausente) in buscas.items():
            with self.subTest(termo=termo):
                response = self.client.get(reverse("clientes_lista"), {"q": termo})
                self.assertContains(response, esperado)
                self.assertNotContains(response, ausente)

        response = self.client.get(reverse("clientes_lista"))
        self.assertContains(response, "Ativo")
        self.assertContains(response, "Inativo")
        self.assertContains(response, reverse("cliente_criar"))

    def test_detalhes_e_edicao_carregam_e_atualizam_dados(self):
        cliente = Cliente.objects.create(nome="Carla Lima")
        response = self.client.get(reverse("cliente_detalhes", args=(cliente.pk,)))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Carla Lima")
        self.assertContains(response, reverse("cliente_editar", args=(cliente.pk,)))

        response = self.client.post(
            reverse("cliente_editar", args=(cliente.pk,)),
            {"nome": "Carla Mendes", "telefone": "11999990000", "endereco": "Rua Nova"},
            follow=True,
        )

        cliente.refresh_from_db()
        self.assertRedirects(
            response,
            reverse("cliente_detalhes", args=(cliente.pk,)),
        )
        self.assertEqual(cliente.nome, "Carla Mendes")
        self.assertEqual(cliente.telefone, "11999990000")
        self.assertContains(response, "atualizado com sucesso")

    def test_exclusao_post_remove_cliente_sem_vendas_e_get_nao_altera_dados(self):
        cliente = Cliente.objects.create(nome="Diego Costa")
        url = reverse("cliente_excluir", args=(cliente.pk,))

        response = self.client.get(url)
        self.assertEqual(response.status_code, 405)
        self.assertTrue(Cliente.objects.filter(pk=cliente.pk).exists())

        response = self.client.post(url, follow=True)

        self.assertRedirects(response, reverse("clientes_lista"))
        self.assertFalse(Cliente.objects.filter(pk=cliente.pk).exists())
        self.assertContains(response, "excluído com sucesso")

    def test_exclusao_com_vendas_desativa_e_preserva_historico(self):
        cliente = Cliente.objects.create(nome="Elisa Rocha")
        venda = self.criar_venda(cliente)

        response = self.client.post(
            reverse("cliente_excluir", args=(cliente.pk,)),
            follow=True,
        )

        cliente.refresh_from_db()
        self.assertFalse(cliente.ativo)
        self.assertTrue(Venda.objects.filter(pk=venda.pk).exists())
        self.assertContains(response, "desativado")
        self.assertContains(response, "histórico de vendas foi preservado")


class VendaViewsTests(AuthenticatedTestCase):
    def setUp(self):
        super().setUp()
        self.cliente = Cliente.objects.create(nome="Ana Cliente")

    def dados_venda(self, **overrides):
        dados = {
            "cliente": str(self.cliente.pk),
            "valor_total": "100.00",
            "quantidade_parcelas": "3",
            "primeiro_vencimento": timezone.localdate().isoformat(),
        }
        dados.update(overrides)
        return dados

    def test_cadastro_gera_parcelas_e_salva_ajuste_de_centavos(self):
        response = self.client.post(
            reverse("venda_criar"),
            self.dados_venda(),
            follow=True,
        )

        venda = Venda.objects.get()
        parcelas = list(venda.parcelas.all())
        self.assertRedirects(
            response,
            reverse("venda_detalhes", args=(venda.pk,)),
        )
        self.assertEqual(venda.cliente, self.cliente)
        self.assertEqual(venda.valor_total, Decimal("100.00"))
        self.assertEqual(
            [parcela.valor_original for parcela in parcelas],
            [Decimal("33.33"), Decimal("33.33"), Decimal("33.34")],
        )
        self.assertEqual(
            sum((parcela.valor_original for parcela in parcelas), Decimal("0.00")),
            venda.valor_total,
        )
        self.assertEqual(
            parcelas[0].vencimento,
            date.fromisoformat(self.dados_venda()["primeiro_vencimento"]),
        )
        self.assertContains(response, "Venda registrada com 3 parcela(s).")
        self.assertTemplateUsed(response, "vendas/detalhes.html")

    def test_cadastro_rejeita_valores_e_parcelamentos_invalidos(self):
        casos_invalidos = (
            {"valor_total": "0.00"},
            {"quantidade_parcelas": "0"},
            {"valor_total": "0.02", "quantidade_parcelas": "3"},
            {
                "primeiro_vencimento": (
                    timezone.localdate() - timedelta(days=1)
                ).isoformat()
            },
        )
        for alteracoes in casos_invalidos:
            with self.subTest(alteracoes=alteracoes):
                response = self.client.post(
                    reverse("venda_criar"),
                    self.dados_venda(**alteracoes),
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(Venda.objects.count(), 0)

    def test_cadastro_nao_permite_cliente_inativo(self):
        cliente_inativo = Cliente.objects.create(
            nome="Cliente inativo",
            ativo=False,
        )
        response = self.client.post(
            reverse("venda_criar"),
            self.dados_venda(cliente=str(cliente_inativo.pk)),
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Venda.objects.count(), 0)
        self.assertContains(response, "Não foi possível registrar a venda.")

    def test_lista_exibe_venda_e_link_para_detalhes(self):
        venda = Venda.objects.create(
            cliente=self.cliente,
            valor_total=Decimal("100.00"),
            quantidade_parcelas=3,
            primeiro_vencimento=timezone.localdate(),
        )

        response = self.client.get(reverse("vendas_lista"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.cliente.nome)
        self.assertContains(response, "R$ 100,00")
        self.assertContains(response, "R$ 0,00")
        self.assertContains(response, reverse("venda_detalhes", args=(venda.pk,)))
        self.assertContains(response, "Em aberto")
        self.assertContains(response, reverse("venda_criar"))

    def test_detalhes_mostram_todas_as_parcelas_e_seus_valores(self):
        venda = Venda.objects.create(
            cliente=self.cliente,
            valor_total=Decimal("100.00"),
            quantidade_parcelas=3,
            primeiro_vencimento=timezone.localdate(),
        )

        response = self.client.get(reverse("venda_detalhes", args=(venda.pk,)))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "vendas/detalhes.html")
        self.assertContains(response, self.cliente.nome)
        self.assertContains(response, "33,33")
        self.assertContains(response, "33,34")
        self.assertContains(response, reverse("vendas_lista"))


class PagamentoViewsTests(AuthenticatedTestCase):
    def setUp(self):
        super().setUp()
        self.cliente = Cliente.objects.create(nome="Cliente de pagamentos")
        hoje = timezone.localdate()
        self.venda = Venda.objects.create(
            cliente=self.cliente,
            data_venda=hoje,
            valor_total=Decimal("100.00"),
            quantidade_parcelas=1,
            primeiro_vencimento=hoje,
        )
        self.parcela = self.venda.parcelas.get()

    def registrar(self, valor, data_pagamento=None, follow=True):
        return self.client.post(
            reverse("pagamento_criar"),
            {
                "parcela": str(self.parcela.pk),
                "valor": str(valor),
                "data_pagamento": (
                    data_pagamento or timezone.localdate()
                ).isoformat(),
            },
            follow=follow,
        )

    def test_pagamentos_parciais_sao_persistidos_e_atualizam_saldo(self):
        for valor, saldo_esperado in (
            ("25.00", Decimal("75.00")),
            ("35.00", Decimal("40.00")),
        ):
            with self.subTest(valor=valor):
                response = self.registrar(valor)
                self.parcela.refresh_from_db()
                self.assertContains(response, "registrado com sucesso")
                self.assertEqual(self.parcela.total_pago, Decimal("100.00") - saldo_esperado)
                self.assertEqual(self.parcela.saldo, saldo_esperado)

        self.assertEqual(Pagamento.objects.filter(parcela=self.parcela).count(), 2)

        self.registrar("40.00")
        self.parcela.refresh_from_db()
        self.assertEqual(self.parcela.total_pago, Decimal("100.00"))
        self.assertEqual(self.parcela.saldo, Decimal("0.00"))
        self.assertEqual(self.parcela.situacao, Parcela.SITUACAO_PAGA)

    def test_pagamento_total_em_uma_operacao_quita_venda_e_parcela(self):
        response = self.registrar("100.00", follow=False)

        self.assertRedirects(response, reverse("pagamentos_lista"))
        self.parcela.refresh_from_db()
        self.venda.refresh_from_db()
        self.assertEqual(Pagamento.objects.filter(parcela=self.parcela).count(), 1)
        self.assertEqual(self.parcela.total_pago, Decimal("100.00"))
        self.assertEqual(self.parcela.saldo, Decimal("0.00"))
        self.assertEqual(self.parcela.situacao, Parcela.SITUACAO_PAGA)
        self.assertEqual(self.venda.saldo_total, Decimal("0.00"))
        self.assertEqual(self.venda.situacao, "quitada")

    def test_rejeita_valores_zero_negativos_e_acima_do_saldo(self):
        for valor in ("0.00", "-1.00", "100.01"):
            with self.subTest(valor=valor):
                response = self.registrar(valor, follow=False)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(Pagamento.objects.count(), 0)
                self.assertContains(
                    response,
                    "Não foi possível registrar o pagamento.",
                )

    def test_data_futura_e_rejeitada_sem_persistir_pagamento(self):
        data_futura = timezone.localdate() + timedelta(days=1)
        response = self.registrar("10.00", data_pagamento=data_futura, follow=False)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Pagamento.objects.count(), 0)
        self.assertContains(response, "A data do pagamento não pode estar no futuro.")

    def test_formulario_lista_somente_parcelas_com_saldo(self):
        response = self.client.get(reverse("pagamento_criar"))
        self.assertContains(response, "Cliente de pagamentos")
        self.assertContains(response, "saldo R$ 100,00")

        self.registrar("100.00")
        response = self.client.get(reverse("pagamento_criar"))
        self.assertNotContains(response, "saldo R$ 100,00")

    def test_historico_exibe_pagamentos_cancelados_sem_conta_los_no_saldo(self):
        pagamento_cancelado = Pagamento.objects.create(
            parcela=self.parcela,
            valor=Decimal("20.00"),
        )
        pagamento_cancelado.cancelar("Lançamento incorreto")
        Pagamento.objects.create(
            parcela=self.parcela,
            valor=Decimal("15.00"),
        )

        self.parcela.refresh_from_db()
        response = self.client.get(reverse("pagamentos_lista"))

        self.assertEqual(Pagamento.objects.filter(parcela=self.parcela).count(), 2)
        self.assertEqual(self.parcela.total_pago, Decimal("15.00"))
        self.assertEqual(self.parcela.saldo, Decimal("85.00"))
        self.assertContains(response, "Lançamento incorreto")
        self.assertContains(response, "Cancelado")
        self.assertContains(response, "Válido")
        self.assertContains(response, "Cliente de pagamentos")
        self.assertContains(response, reverse("pagamento_criar"))


class InadimplenciaViewsTests(AuthenticatedTestCase):
    def criar_parcela(self, vencimento, cliente=None, valor=Decimal("100.00")):
        cliente = cliente or Cliente.objects.create(nome="Cliente em atraso")
        data_venda = min(vencimento, timezone.localdate())
        venda = Venda.objects.create(
            cliente=cliente,
            data_venda=data_venda,
            valor_total=valor,
            quantidade_parcelas=1,
            primeiro_vencimento=vencimento,
        )
        return venda.parcelas.get()

    def test_lista_usa_saldo_parcial_e_recalcula_dias_de_atraso(self):
        hoje = timezone.localdate()
        parcela = self.criar_parcela(hoje - timedelta(days=1))
        Pagamento.objects.create(
            parcela=parcela,
            valor=Decimal("40.00"),
            data_pagamento=hoje,
        )

        response = self.client.get(reverse("inadimplencia_lista"))
        atraso = response.context["atrasos"][0]

        self.assertEqual(response.context["clientes_inadimplentes_count"], 1)
        self.assertEqual(atraso.saldo_em_aberto, Decimal("60.00"))
        self.assertEqual(atraso.dias_atraso, 1)
        self.assertContains(response, "R$ 60,00")
        self.assertNotContains(response, "R$ 100,00")
        self.assertContains(response, "Vencida parcialmente paga")

        with patch(
            "core.views.timezone.localdate",
            return_value=hoje + timedelta(days=2),
        ):
            response = self.client.get(reverse("inadimplencia_lista"))
        self.assertEqual(response.context["atrasos"][0].dias_atraso, 3)

        Pagamento.objects.create(
            parcela=parcela,
            valor=Decimal("60.00"),
            data_pagamento=hoje,
        )
        response = self.client.get(reverse("inadimplencia_lista"))
        self.assertEqual(response.context["atrasos"], [])
        self.assertEqual(response.context["clientes_inadimplentes_count"], 0)

    def test_ignora_vencimento_de_hoje_e_parcela_totalmente_paga(self):
        hoje = timezone.localdate()
        self.criar_parcela(hoje)
        parcela_quitada = self.criar_parcela(hoje - timedelta(days=2))
        Pagamento.objects.create(
            parcela=parcela_quitada,
            valor=parcela_quitada.valor_original,
            data_pagamento=hoje,
        )

        response = self.client.get(reverse("inadimplencia_lista"))

        self.assertEqual(response.context["atrasos"], [])
        self.assertEqual(response.context["clientes_inadimplentes_count"], 0)

    def test_conta_clientes_distintos_com_varias_parcelas_vencidas(self):
        hoje = timezone.localdate()
        cliente_com_varias_parcelas = Cliente.objects.create(
            nome="Cliente com varias parcelas"
        )
        self.criar_parcela(
            hoje - timedelta(days=1),
            cliente=cliente_com_varias_parcelas,
        )
        self.criar_parcela(
            hoje - timedelta(days=3),
            cliente=cliente_com_varias_parcelas,
        )
        self.criar_parcela(hoje - timedelta(days=2))

        response = self.client.get(reverse("inadimplencia_lista"))

        self.assertEqual(len(response.context["atrasos"]), 3)
        self.assertEqual(response.context["clientes_inadimplentes_count"], 2)

    def test_pagamento_cancelado_nao_reduz_saldo_em_atraso(self):
        hoje = timezone.localdate()
        parcela = self.criar_parcela(hoje - timedelta(days=3))
        pagamento = Pagamento.objects.create(
            parcela=parcela,
            valor=Decimal("35.00"),
            data_pagamento=hoje,
        )
        pagamento.cancelar("Lançamento cancelado")

        response = self.client.get(reverse("inadimplencia_lista"))
        atraso = response.context["atrasos"][0]

        self.assertEqual(atraso.saldo_em_aberto, Decimal("100.00"))
        self.assertEqual(atraso.dias_atraso, 3)
        self.assertContains(response, "R$ 100,00")
