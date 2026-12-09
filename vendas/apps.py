# Configuração do app "vendas" (gerado pelo startapp). O Django usa isso
# quando eu coloco 'vendas' no INSTALLED_APPS.
from django.apps import AppConfig


class VendasConfig(AppConfig):
    # name = caminho Python do app
    name = 'vendas'