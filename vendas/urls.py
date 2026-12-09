# Rotas do app vendas (incluídas no config/urls.py com prefixo vazio).
# path(caminho, view, name=...). O "name" é o apelido da rota: uso ele no
# redirect("evento_lista") e no {% url 'evento_lista' %} dos templates, assim
# se o caminho mudar eu não preciso mudar em todo lugar.
# <int:pk> e <uuid:pk> são conversores: pegam esse pedaço da URL, convertem
# pro tipo certo e passam como parâmetro "pk" pra view. Se não for um número
# (ou UUID) válido, já dá 404 sem nem chamar a view.
from django.urls import path

from . import views

urlpatterns = [
    # --- Área administrativa (todas exigem login, por isso "gerenciar/") ---
    path("gerenciar/eventos/", views.evento_lista, name="evento_lista"),
    path("gerenciar/eventos/novo/", views.evento_criar, name="evento_criar"),
    path("gerenciar/eventos/<int:pk>/editar/", views.evento_editar, name="evento_editar"),
    path("gerenciar/eventos/<int:pk>/excluir/", views.evento_excluir, name="evento_excluir"),
    path("gerenciar/eventos/<int:pk>/inativar/", views.evento_inativar, name="evento_inativar"),
    path("gerenciar/dashboard/", views.dashboard, name="dashboard"),
    # Endpoint JSON que o JavaScript do dashboard consulta a cada 2 segundos
    path("gerenciar/dashboard/dados/", views.dashboard_dados, name="dashboard_dados"),
    path("gerenciar/simular/", views.simular_demanda, name="simular_demanda"),
    # --- Área pública (cliente, sem login) ---
    # "" = página inicial: a loja com os eventos disponíveis
    path("", views.eventos_disponiveis, name="eventos_disponiveis"),
    path("eventos/<int:evento_pk>/comprar/", views.comprar, name="comprar"),
    # A compra usa <uuid:pk> porque o id da compra é UUID (ver models.py)
    path("compras/<uuid:pk>/", views.compra_detalhe, name="compra_detalhe"),
    # Endpoint JSON que a página de acompanhamento consulta (polling)
    path("compras/<uuid:pk>/status/", views.compra_status, name="compra_status"),
]