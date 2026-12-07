# fila_orbita_7294
import random
import time

from celery import shared_task
from celery.utils.log import get_task_logger
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import Compra, Evento, Pagamento

logger = get_task_logger(__name__)


def _sortear_resultado():
    forcado = settings.PAGAMENTO_RESULTADO_FORCADO
    if forcado is not None:
        if forcado not in ("APROVADO", "RECUSADO"):
            raise ValueError(
                "PAGAMENTO_RESULTADO_FORCADO deve ser APROVADO ou RECUSADO."
            )
        return Pagamento.Status[forcado]
    if random.random() < settings.PAGAMENTO_TAXA_APROVACAO:
        return Pagamento.Status.APROVADO
    return Pagamento.Status.RECUSADO


@shared_task
def processar_pagamento(compra_id):
    resultado = _sortear_resultado()

    # 1) Marca a compra como em processamento (transação curta)
    with transaction.atomic():
        compra = Compra.objects.select_for_update().get(pk=compra_id)
        if compra.status != Compra.Status.AGUARDANDO_PAGAMENTO:
            logger.warning(
                "[pagamentos] compra %s ignorada: status %s",
                compra_id,
                compra.status,
            )
            return
        compra.status = Compra.Status.PROCESSANDO_PAGAMENTO
        compra.save(update_fields=["status", "atualizada_em"])
        Pagamento.objects.create(compra=compra, status=Pagamento.Status.PROCESSANDO)

    # 2) Simula o tempo de processamento, fora de qualquer transação
    time.sleep(
        random.uniform(settings.PAGAMENTO_ATRASO_MIN, settings.PAGAMENTO_ATRASO_MAX)
    )

    # 3) Grava o resultado
    with transaction.atomic():
        compra = Compra.objects.select_for_update().get(pk=compra_id)
        pagamento = Pagamento.objects.get(compra=compra)
        pagamento.status = resultado
        pagamento.processado_em = timezone.now()
        pagamento.save(update_fields=["status", "processado_em"])

        if resultado == Pagamento.Status.APROVADO:
            compra.status = Compra.Status.PAGAMENTO_APROVADO
            compra.save(update_fields=["status", "atualizada_em"])
            transaction.on_commit(lambda: emitir_ingressos.delay(str(compra.pk)))
        else:
            if not compra.reserva_devolvida:
                evento = Evento.objects.select_for_update().get(pk=compra.evento_id)
                evento.quantidade_disponivel += compra.quantidade
                evento.save(update_fields=["quantidade_disponivel"])
                compra.reserva_devolvida = True
            compra.status = Compra.Status.PAGAMENTO_RECUSADO
            compra.save(
                update_fields=["status", "reserva_devolvida", "atualizada_em"]
            )
        
    logger.info("[pagamentos] compra %s -> %s", compra_id, resultado.name)


@shared_task
def emitir_ingressos(compra_id):
    logger.info("[ingressos] compra %s", compra_id)


@shared_task
def enviar_notificacao(compra_id):
    logger.info("[notificacoes] compra %s", compra_id)