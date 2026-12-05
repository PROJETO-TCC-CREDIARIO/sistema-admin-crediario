from django import forms

from core.models import Cliente, Venda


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
