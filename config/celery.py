# fila_orbita_7294
# Aqui eu crio a "aplicação" do Celery, que é quem conecta no RabbitMQ,
# publica as mensagens e (nos workers) consome as filas.
import os

from celery import Celery

# O Celery precisa saber qual settings do Django usar, porque as tarefas
# mexem nos models. setdefault só define se ainda não estiver definido.
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

# Cria a app Celery. "config" é só o nome dela (o mesmo do pacote).
# É por isso que no docker-compose eu rodo "celery -A config worker".
app = Celery("config")
# Lê as configurações do settings.py do Django, mas só as que começam com
# CELERY_ (ex.: CELERY_BROKER_URL vira broker_url no Celery).
app.config_from_object("django.conf:settings", namespace="CELERY")
# Procura automaticamente um arquivo tasks.py em cada app do INSTALLED_APPS
# e registra as tarefas (@shared_task) de lá. No meu caso, vendas/tasks.py.
app.autodiscover_tasks()