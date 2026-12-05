from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import connection
from django.db.models.deletion import ProtectedError
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Cliente, Pagamento, Parcela, Venda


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

    def test_venda_rejeita_cliente_inativo_e_parcelas_sem_valor(self):
        self.cliente.ativo = False
        self.cliente.save()

        with self.assertRaises(ValidationError):
            self.criar_venda(valor=Decimal("1.00"), quantidade=1)

        self.cliente.ativo = True
        self.cliente.save()
        with self.assertRaises(ValidationError):
            self.criar_venda(valor=Decimal("0.02"), quantidade=3)

    def test_valores_de_venda_e_pagamento_devem_ser_positivos(self):
        with self.assertRaises(ValidationError):
            self.criar_venda(valor=Decimal("0.00"), quantidade=1)

        venda = self.criar_venda(
            valor=Decimal("1.00"),
            quantidade=1,
        )
        with self.assertRaises(ValidationError):
            Pagamento.objects.create(
                parcela=venda.parcelas.get(),
                valor=Decimal("0.00"),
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
