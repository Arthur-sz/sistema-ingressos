from django.urls import path

from . import views

urlpatterns = [
    path("gerenciar/eventos/", views.evento_lista, name="evento_lista"),
    path("gerenciar/eventos/novo/", views.evento_criar, name="evento_criar"),
    path("gerenciar/eventos/<int:pk>/editar/", views.evento_editar, name="evento_editar"),
    path("gerenciar/eventos/<int:pk>/excluir/", views.evento_excluir, name="evento_excluir"),
    path("gerenciar/eventos/<int:pk>/inativar/", views.evento_inativar, name="evento_inativar"),
]