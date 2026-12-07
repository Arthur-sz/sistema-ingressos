# fila_orbita_7294
from celery import shared_task
from celery.utils.log import get_task_logger

logger = get_task_logger(__name__)


@shared_task
def processar_pagamento(compra_id):
    logger.info("[pagamentos] compra %s", compra_id)


@shared_task
def emitir_ingressos(compra_id):
    logger.info("[ingressos] compra %s", compra_id)


@shared_task
def enviar_notificacao(compra_id):
    logger.info("[notificacoes] compra %s", compra_id)