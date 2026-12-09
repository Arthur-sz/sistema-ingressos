from django.urls import path

from . import views

urlpatterns = [
    path("gerenciar/eventos/", views.evento_lista, name="evento_lista"),
    path("gerenciar/eventos/novo/", views.evento_criar, name="evento_criar"),
    path("gerenciar/eventos/<int:pk>/editar/", views.evento_editar, name="evento_editar"),
    path("gerenciar/eventos/<int:pk>/excluir/", views.evento_excluir, name="evento_excluir"),
    path("gerenciar/eventos/<int:pk>/inativar/", views.evento_inativar, name="evento_inativar"),
    path("gerenciar/dashboard/", views.dashboard, name="dashboard"),
    path("gerenciar/dashboard/dados/", views.dashboard_dados, name="dashboard_dados"),
    path("gerenciar/simular/", views.simular_demanda, name="simular_demanda"),
    path("", views.eventos_disponiveis, name="eventos_disponiveis"),
    path("eventos/<int:evento_pk>/comprar/", views.comprar, name="comprar"),
    path("compras/<uuid:pk>/", views.compra_detalhe, name="compra_detalhe"),
    path("compras/<uuid:pk>/status/", views.compra_status, name="compra_status"),
]