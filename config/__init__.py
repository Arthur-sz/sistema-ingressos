# Importo a app do Celery aqui pra ela ser carregada junto com o Django.
# Assim, quando o Django sobe, o @shared_task do tasks.py já sabe em qual
# app Celery se registrar, e o .delay() funciona dentro das views.
from .celery import app as celery_app

# __all__ define o que é exportado quando alguém faz "from config import *"
__all__ = ("celery_app",)