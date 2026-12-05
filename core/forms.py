from django import forms

from core.models import Cliente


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
