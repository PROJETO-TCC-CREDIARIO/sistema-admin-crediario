from decimal import Decimal

from django import forms
from django.db.models import DecimalField, F, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.utils.formats import number_format

from core.models import Cliente, Pagamento, Parcela, Venda


class ClienteForm(forms.ModelForm):
    class Meta:
        model = Cliente
        fields = ("nome", "telefone", "endereco")
        labels = {
            "nome": "Nome",
            "telefone": "Telefone",
            "endereco": "Endereço",
        }
        error_messages = {
            "nome": {"required": "Informe o nome do cliente."},
        }
        widgets = {
            "nome": forms.TextInput(attrs={"autocomplete": "name"}),
            "telefone": forms.TextInput(attrs={"autocomplete": "tel"}),
            "endereco": forms.Textarea(attrs={"autocomplete": "street-address"}),
        }

    def clean_nome(self):
        nome = self.cleaned_data["nome"].strip()
        if not nome:
            raise forms.ValidationError("Informe o nome do cliente.")
        return nome

    def clean_telefone(self):
        return self.cleaned_data["telefone"].strip()

    def clean_endereco(self):
        return self.cleaned_data["endereco"].strip()


class VendaForm(forms.ModelForm):
    class Meta:
        model = Venda
        fields = ("cliente", "valor_total", "quantidade_parcelas", "primeiro_vencimento")
        labels = {
            "cliente": "Cliente",
            "valor_total": "Valor total",
            "quantidade_parcelas": "Quantidade de parcelas",
            "primeiro_vencimento": "Data do primeiro vencimento",
        }
        help_texts = {
            "quantidade_parcelas": (
                "Se houver diferença de centavos, ela será somada à última parcela."
            ),
        }
        widgets = {
            "valor_total": forms.NumberInput(attrs={"min": "0.01", "step": "0.01"}),
            "quantidade_parcelas": forms.NumberInput(attrs={"min": "1", "step": "1"}),
            "primeiro_vencimento": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["cliente"].queryset = Cliente.objects.filter(ativo=True).order_by(
            "nome",
            "pk",
        )
        self.fields["cliente"].empty_label = "Selecione um cliente"


class ParcelaAbertaChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, parcela):
        saldo = parcela.valor_original - parcela.total_pago_atual
        saldo_formatado = number_format(saldo, decimal_pos=2)
        return (
            f"{parcela.venda.cliente.nome} — Parcela {parcela.numero}/"
            f"{parcela.venda.quantidade_parcelas} — saldo R$ {saldo_formatado}"
        )


class PagamentoForm(forms.ModelForm):
    parcela = ParcelaAbertaChoiceField(
        queryset=Parcela.objects.none(),
        label="Parcela",
        empty_label="Selecione uma parcela em aberto",
        help_text="Somente parcelas com saldo disponível aparecem nesta lista.",
    )

    class Meta:
        model = Pagamento
        fields = ("parcela", "valor", "data_pagamento")
        labels = {
            "valor": "Valor recebido",
            "data_pagamento": "Data do pagamento",
        }
        help_texts = {
            "valor": "O pagamento pode ser parcial, mas não pode exceder o saldo.",
        }
        widgets = {
            "valor": forms.NumberInput(attrs={"min": "0.01", "step": "0.01"}),
            "data_pagamento": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["parcela"].queryset = (
            Parcela.objects.select_related("venda__cliente")
            .annotate(
                total_pago_atual=Coalesce(
                    Sum(
                        "pagamentos__valor",
                        filter=Q(pagamentos__status=Pagamento.STATUS_VALIDO),
                    ),
                    Value(Decimal("0.00")),
                    output_field=DecimalField(max_digits=12, decimal_places=2),
                )
            )
            .filter(total_pago_atual__lt=F("valor_original"))
            .order_by("venda__cliente__nome", "venda_id", "numero")
        )
