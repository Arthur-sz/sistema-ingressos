# Formulários: geram o HTML dos campos (form.as_p no template) e validam os
# dados que chegam no POST antes de eu usar.
from django import forms

from .models import Evento


# ModelForm: formulário gerado automaticamente a partir do model Evento.
# Ele já sabe o tipo e as validações de cada campo pelo model.
class EventoForm(forms.ModelForm):
    class Meta:
        model = Evento
        # Campos que aparecem no formulário. quantidade_disponivel NÃO está
        # aqui de propósito: ela é calculada pela view, o usuário não digita.
        fields = [
            "nome",
            "descricao",
            "local",
            "data_hora",
            "valor_unitario",
            "quantidade_total",
            "status",
        ]
        # widgets: muda como o campo é desenhado no HTML.
        # type="datetime-local" faz o navegador mostrar um seletor de data e hora.
        # format: é o formato que esse input do HTML exige ("2026-12-10T20:00"),
        # senão na edição o campo aparece vazio.
        widgets = {
            "data_hora": forms.DateTimeInput(
                attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"
            ),
        }

    # Métodos clean_<campo>: o Django chama automaticamente no form.is_valid()
    # pra validar um campo específico. Devolvo o valor se estiver ok, ou lanço
    # ValidationError, e a mensagem aparece embaixo do campo.
    def clean_valor_unitario(self):
        # cleaned_data = dados já convertidos pro tipo certo (aqui, Decimal)
        valor = self.cleaned_data["valor_unitario"]
        if valor <= 0:
            raise forms.ValidationError("O valor deve ser maior que zero.")
        return valor

    def clean_quantidade_total(self):
        quantidade = self.cleaned_data["quantidade_total"]
        if quantidade < 1:
            raise forms.ValidationError("A quantidade deve ser de pelo menos 1.")
        return quantidade

# Form comum (não ligado a model), porque a compra não é criada direto pelo
# form: os dados vão pro registrar_compra() do services.py.
# Os nomes dos campos são iguais aos parâmetros do registrar_compra, por isso
# na view eu consigo passar **form.cleaned_data direto.
class CompraForm(forms.Form):
    nome_cliente = forms.CharField(label="Nome completo", max_length=200)
    # EmailField valida o formato do e-mail
    email_cliente = forms.EmailField(label="E-mail")
    # min_value=1 já barra 0 ou negativo no próprio formulário
    quantidade = forms.IntegerField(label="Quantidade de ingressos", min_value=1)