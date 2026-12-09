# fila_orbita_7294
import random
import time

from celery import Task, shared_task
from celery.utils.log import get_task_logger
from django.conf import settings
from django.db import OperationalError, transaction
from django.utils import timezone
from .models import Compra, Evento, Ingresso, Notificacao, Pagamento

logger = get_task_logger(__name__)


class FalhaTemporaria(Exception):
    """Falha passageira: a tarefa é repetida automaticamente."""


class TarefaCompra(Task):
    """Base das tarefas do fluxo: novas tentativas, log de erros e status ERRO."""

    autoretry_for = (FalhaTemporaria, OperationalError)
    max_retries = settings.TAREFA_MAX_TENTATIVAS
    default_retry_delay = settings.TAREFA_INTERVALO_TENTATIVA

    def on_retry(self, exc, task_id, args, kwargs, einfo):
        logger.warning(
            "[%s] compra %s: falha na tentativa %s de %s (%s); nova tentativa em %ss",
            self.name,
            args[0],
            self.request.retries + 1,
            self.max_retries + 1,
            exc,
            self.default_retry_delay,
        )

    def on_failure(self, exc, task_id, args, kwargs, einfo):
        logger.error(
            "[%s] compra %s: falhou após %s tentativa(s): %r",
            self.name,
            args[0],
            self.request.retries + 1,
            exc,
        )
        _marcar_erro(args[0], f"{self.name}: {exc!r}")


def _simular_falha(etapa):
    if random.random() < settings.SIMULAR_FALHA_TAXA:
        raise FalhaTemporaria(f"falha simulada em {etapa}")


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


def _devolver_reserva(compra):
    """Devolve os ingressos ao evento uma única vez. Chamar com a compra travada."""
    if compra.reserva_devolvida:
        return
    evento = Evento.objects.select_for_update().get(pk=compra.evento_id)
    evento.quantidade_disponivel += compra.quantidade
    evento.save(update_fields=["quantidade_disponivel"])
    compra.reserva_devolvida = True


def _marcar_erro(compra_id, motivo):
    with transaction.atomic():
        compra = Compra.objects.select_for_update().filter(pk=compra_id).first()
        if compra is None or compra.status in (
            Compra.Status.CONCLUIDO,
            Compra.Status.PAGAMENTO_RECUSADO,
            Compra.Status.ERRO,
        ):
            return
        pagamento = Pagamento.objects.filter(compra=compra).first()
        if pagamento is None or pagamento.status != Pagamento.Status.APROVADO:
            # O cliente não pagou: os ingressos voltam a ficar disponíveis
            _devolver_reserva(compra)
        compra.status = Compra.Status.ERRO
        compra.erro = motivo
        compra.save(
            update_fields=["status", "erro", "reserva_devolvida", "atualizada_em"]
        )


@shared_task(base=TarefaCompra)
def processar_pagamento(compra_id):
    resultado = _sortear_resultado()

    # 1) Marca a compra como em processamento (transação curta).
    # PROCESSANDO_PAGAMENTO também é aceito: é a mensagem reentregue de um
    # worker que caiu no meio do processamento.
    with transaction.atomic():
        compra = Compra.objects.select_for_update().get(pk=compra_id)
        if compra.status not in (
            Compra.Status.AGUARDANDO_PAGAMENTO,
            Compra.Status.PROCESSANDO_PAGAMENTO,
        ):
            logger.warning(
                "[pagamentos] compra %s ignorada: status %s",
                compra_id,
                compra.status,
            )
            return
        compra.status = Compra.Status.PROCESSANDO_PAGAMENTO
        compra.save(update_fields=["status", "atualizada_em"])
        Pagamento.objects.get_or_create(
            compra=compra, defaults={"status": Pagamento.Status.PROCESSANDO}
        )

    # 2) Simula o tempo de processamento, fora de qualquer transação
    time.sleep(
        random.uniform(settings.PAGAMENTO_ATRASO_MIN, settings.PAGAMENTO_ATRASO_MAX)
    )

    _simular_falha("pagamento")

    # 3) Grava o resultado
    with transaction.atomic():
        compra = Compra.objects.select_for_update().get(pk=compra_id)
        pagamento = Pagamento.objects.get(compra=compra)
        if pagamento.status != Pagamento.Status.PROCESSANDO:
            # Outra entrega da mesma mensagem já gravou o resultado
            logger.warning(
                "[pagamentos] compra %s já processada: %s", compra_id, pagamento.status
            )
            return
        pagamento.status = resultado
        pagamento.processado_em = timezone.now()
        pagamento.save(update_fields=["status", "processado_em"])

        if resultado == Pagamento.Status.APROVADO:
            compra.status = Compra.Status.PAGAMENTO_APROVADO
            compra.save(update_fields=["status", "atualizada_em"])
            transaction.on_commit(lambda: emitir_ingressos.delay(str(compra.pk)))
        else:
            _devolver_reserva(compra)
            compra.status = Compra.Status.PAGAMENTO_RECUSADO
            compra.save(
                update_fields=["status", "reserva_devolvida", "atualizada_em"]
            )

    logger.info("[pagamentos] compra %s -> %s", compra_id, resultado.name)


@shared_task(base=TarefaCompra)
def emitir_ingressos(compra_id):
    # 1) Marca a compra como em emissão (transação curta).
    # EMITINDO_INGRESSOS também é aceito: mensagem reentregue após queda do worker.
    with transaction.atomic():
        compra = Compra.objects.select_for_update().get(pk=compra_id)
        if compra.status not in (
            Compra.Status.PAGAMENTO_APROVADO,
            Compra.Status.EMITINDO_INGRESSOS,
        ):
            logger.warning(
                "[ingressos] compra %s ignorada: status %s",
                compra_id,
                compra.status,
            )
            return
        compra.status = Compra.Status.EMITINDO_INGRESSOS
        compra.save(update_fields=["status", "atualizada_em"])

    # 2) Simula o tempo de emissão, fora de qualquer transação
    time.sleep(
        random.uniform(settings.EMISSAO_ATRASO_MIN, settings.EMISSAO_ATRASO_MAX)
    )

    _simular_falha("emissao")

    # 3) Emite um ingresso por unidade comprada; (compra, numero) é único,
    # então uma reentrega nunca duplica ingressos
    with transaction.atomic():
        compra = Compra.objects.select_for_update().get(pk=compra_id)
        if compra.status != Compra.Status.EMITINDO_INGRESSOS:
            logger.warning(
                "[ingressos] compra %s já emitida: %s", compra_id, compra.status
            )
            return
        for numero in range(1, compra.quantidade + 1):
            Ingresso.objects.get_or_create(
                compra=compra,
                numero=numero,
                defaults={
                    "evento": compra.evento,
                    "nome_cliente": compra.nome_cliente,
                    "emitido_em": timezone.now(),
                },
            )
        total = Ingresso.objects.filter(compra=compra).count()
        if total != compra.quantidade:
            raise RuntimeError(
                f"Compra {compra_id}: {total} ingresso(s) para {compra.quantidade} comprado(s)."
            )
        compra.status = Compra.Status.AGUARDANDO_NOTIFICACAO
        compra.save(update_fields=["status", "atualizada_em"])
        transaction.on_commit(lambda: enviar_notificacao.delay(str(compra.pk)))

    logger.info(
        "[ingressos] compra %s -> %s ingresso(s) emitido(s)",
        compra_id,
        compra.quantidade,
    )


@shared_task(base=TarefaCompra)
def enviar_notificacao(compra_id):
    _simular_falha("notificacao")

    with transaction.atomic():
        compra = Compra.objects.select_for_update().select_related("evento").get(
            pk=compra_id
        )
        if compra.status != Compra.Status.AGUARDANDO_NOTIFICACAO:
            logger.warning(
                "[notificacoes] compra %s ignorada: status %s",
                compra_id,
                compra.status,
            )
            return

        # OneToOne: uma reentrega da mensagem reaproveita o mesmo registro
        notificacao, _ = Notificacao.objects.get_or_create(
            compra=compra,
            defaults={
                "destinatario": compra.email_cliente,
                "mensagem": (
                    f"Olá, {compra.nome_cliente}! Sua compra de {compra.quantidade} "
                    f"ingresso(s) para {compra.evento.nome} foi confirmada. "
                    f"Código da compra: {compra.pk}."
                ),
            },
        )
        # Envio simulado: o "e-mail" vai para o log do worker
        logger.info(
            "[notificacoes] enviando para %s: %s",
            notificacao.destinatario,
            notificacao.mensagem,
        )
        notificacao.status = Notificacao.Status.ENVIADA
        notificacao.enviada_em = timezone.now()
        notificacao.save(update_fields=["status", "enviada_em"])

        compra.status = Compra.Status.CONCLUIDO
        compra.save(update_fields=["status", "atualizada_em"])

    logger.info("[notificacoes] compra %s -> CONCLUIDO", compra_id)