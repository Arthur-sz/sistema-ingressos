from django.contrib import admin

from .models import Compra, Evento, Ingresso, Notificacao, Pagamento

admin.site.register([Evento, Compra, Pagamento, Ingresso, Notificacao])
