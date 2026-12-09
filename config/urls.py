"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
# Rotas "raiz" do projeto. O Django começa por aqui (ROOT_URLCONF no settings).
from django.contrib import admin
from django.urls import path, include

# O Django testa cada path na ordem e usa o primeiro que bater.
urlpatterns = [
    # Painel administrativo pronto do Django (/admin/)
    path('admin/', admin.site.urls),
    # Views prontas de autenticação do Django: /contas/login/, /contas/logout/,
    # troca de senha etc. Por isso o template fica em registration/login.html,
    # que é onde essas views procuram.
    path('contas/', include('django.contrib.auth.urls')),
    # Todo o resto vai pras rotas do meu app (vendas/urls.py)
    path('', include('vendas.urls')),
]
