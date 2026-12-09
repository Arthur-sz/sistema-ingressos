"""
ASGI config for config project.

It exposes the ASGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/6.1/howto/deployment/asgi/
"""
# Arquivo gerado pelo startproject. ASGI é a interface de servidor assíncrono
# (ex.: uvicorn). Eu não uso: rodo com runserver/WSGI. Deixei porque é padrão.

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

application = get_asgi_application()
