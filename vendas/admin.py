# Registra os models no painel /admin/ do Django. Com isso eu consigo ver e
# editar as tabelas pelo navegador (útil pra conferir os dados na apresentação).
from django.contrib import admin

from .models import Compra, Evento, Ingresso, Notificacao, Pagamento

# register aceita uma lista: registra todos de uma vez com a tela padrão
admin.site.register([Evento, Compra, Pagamento, Ingresso, Notificacao])