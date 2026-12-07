from django import forms

from .models import Evento


class EventoForm(forms.ModelForm):
    class Meta:
        model = Evento
        fields = [
            "nome",
            "descricao",
            "local",
            "data_hora",
            "valor_unitario",
            "quantidade_total",
            "status",
        ]
        widgets = {
            "data_hora": forms.DateTimeInput(
                attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"
            ),
        }

    def clean_valor_unitario(self):
        valor = self.cleaned_data["valor_unitario"]
        if valor <= 0:
            raise forms.ValidationError("O valor deve ser maior que zero.")
        return valor

    def clean_quantidade_total(self):
        quantidade = self.cleaned_data["quantidade_total"]
        if quantidade < 1:
            raise forms.ValidationError("A quantidade deve ser de pelo menos 1.")
        return quantidade

class CompraForm(forms.Form):
    nome_cliente = forms.CharField(label="Nome completo", max_length=200)
    email_cliente = forms.EmailField(label="E-mail")
    quantidade = forms.IntegerField(label="Quantidade de ingressos", min_value=1)