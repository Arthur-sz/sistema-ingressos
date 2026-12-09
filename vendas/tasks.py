# fila_orbita_7294
# Tarefas do Celery: são as funções que os WORKERS executam quando consomem
# uma mensagem das filas do RabbitMQ. Não rodam no processo do Django.
#
# Fluxo (cada seta é uma mensagem numa fila diferente):
#   Django --(pagamentos)--> processar_pagamento
#          --(ingressos)--> emitir_ingressos
#          --(notificacoes)--> enviar_notificacao
#
# Duas ideias que eu repito em todas as tarefas:
# 1) IDEMPOTÊNCIA: a mesma mensagem pode chegar mais de uma vez (ACK tardio +
#    worker que caiu). Então toda tarefa olha o status da compra antes de agir
#    e ignora ou retoma, nunca duplica.
# 2) TRANSAÇÕES CURTAS: o time.sleep (simulação) fica FORA das transações, pra
#    não segurar o lock da compra no banco durante 5-10 segundos.

import random
import time

# Task: classe base das tarefas do Celery (uso pra criar a minha TarefaCompra)
# shared_task: decorator que transforma uma função em tarefa do Celery
from celery import Task, shared_task
# Logger do Celery: as mensagens aparecem no log do worker, já com o nome da tarefa
from celery.utils.log import get_task_logger
# settings: pra ler as configs do settings.py (taxas, atrasos...)
from django.conf import settings
# OperationalError: erro de conexão com o banco (ex.: Postgres caiu um instante)
from django.db import OperationalError, transaction
# timezone.now(): data/hora atual com fuso (porque USE_TZ = True)
from django.utils import timezone
from .models import Compra, Evento, Ingresso, Notificacao, Pagamento

# __name__ = "vendas.tasks", o logger fica identificado com o módulo
logger = get_task_logger(__name__)


# Exceção que representa uma falha passageira (que vale a pena tentar de novo)
class FalhaTemporaria(Exception):
    """Falha passageira: a tarefa é repetida automaticamente."""


# Classe base que as 3 tarefas usam (base=TarefaCompra no decorator).
# Assim eu configuro retry e tratamento de erro num lugar só, por herança.
class TarefaCompra(Task):
    """Base das tarefas do fluxo: novas tentativas, log de erros e status ERRO."""

    # Se a tarefa lançar uma dessas exceções, o Celery reagenda ela sozinho
    # (retry automático). Outras exceções falham direto.
    autoretry_for = (FalhaTemporaria, OperationalError)
    # Até 3 novas tentativas (ou seja, 4 execuções no total)
    max_retries = settings.TAREFA_MAX_TENTATIVAS
    # Espera 5 s entre uma tentativa e outra
    default_retry_delay = settings.TAREFA_INTERVALO_TENTATIVA

    # Hook (gancho) que o Celery chama quando vai fazer um retry. Só uso pra log.
    # args[0] é o primeiro argumento da tarefa, ou seja, o compra_id.
    # self.request.retries = quantas vezes já tentou de novo (começa em 0),
    # por isso o +1 pra mostrar "tentativa 1 de 4".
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

    # Hook chamado quando a tarefa falha DE VEZ (esgotou as tentativas ou deu
    # um erro que não está no autoretry_for). Aí registro o erro e marco a
    # compra como ERRO, pra ela não ficar travada num status intermediário.
    def on_failure(self, exc, task_id, args, kwargs, einfo):
        logger.error(
            "[%s] compra %s: falhou após %s tentativa(s): %r",
            self.name,
            args[0],
            self.request.retries + 1,
            exc,
        )
        _marcar_erro(args[0], f"{self.name}: {exc!r}")


# Funções que começam com _ são "privadas" por convenção: uso só aqui dentro.

def _simular_falha(etapa):
    # random.random() devolve um número entre 0 e 1. Se SIMULAR_FALHA_TAXA for
    # 0.5, cai aqui metade das vezes. Com 0 (padrão) nunca falha.
    # Serve pra eu demonstrar o retry na apresentação.
    if random.random() < settings.SIMULAR_FALHA_TAXA:
        raise FalhaTemporaria(f"falha simulada em {etapa}")


def _sortear_resultado():
    # Decide se o pagamento é aprovado ou recusado (simulação de operadora).
    forcado = settings.PAGAMENTO_RESULTADO_FORCADO
    if forcado is not None:
        # Modo forçado (pra demonstração/testes): sempre o mesmo resultado
        if forcado not in ("APROVADO", "RECUSADO"):
            raise ValueError(
                "PAGAMENTO_RESULTADO_FORCADO deve ser APROVADO ou RECUSADO."
            )
        # Status["APROVADO"] pega o item do enum pelo nome
        return Pagamento.Status[forcado]
    # Modo aleatório: 80% aprovado (PAGAMENTO_TAXA_APROVACAO = 0.8)
    if random.random() < settings.PAGAMENTO_TAXA_APROVACAO:
        return Pagamento.Status.APROVADO
    return Pagamento.Status.RECUSADO


def _devolver_reserva(compra):
    """Devolve os ingressos ao evento uma única vez. Chamar com a compra travada."""
    # Se já devolveu antes (mensagem repetida), não faz nada -> idempotente
    if compra.reserva_devolvida:
        return
    # Travo o evento também, porque outras compras podem estar mexendo na
    # quantidade_disponivel dele ao mesmo tempo
    evento = Evento.objects.select_for_update().get(pk=compra.evento_id)
    evento.quantidade_disponivel += compra.quantidade
    evento.save(update_fields=["quantidade_disponivel"])
    # Só marco na memória; quem chama essa função é que dá o compra.save()
    # incluindo "reserva_devolvida" no update_fields
    compra.reserva_devolvida = True


def _marcar_erro(compra_id, motivo):
    # Chamada pelo on_failure: coloca a compra em ERRO e salva o motivo.
    with transaction.atomic():
        # .filter().first() em vez de .get(): se a compra não existir devolve
        # None em vez de lançar exceção (não quero erro dentro do tratamento de erro)
        compra = Compra.objects.select_for_update().filter(pk=compra_id).first()
        # Se a compra já terminou (concluída, recusada ou já em erro), não mexo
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
        # (Se o pagamento JÁ foi aprovado e o erro foi na emissão/notificação,
        # eu não devolvo a reserva, porque o cliente pagou por esses ingressos.)
        compra.status = Compra.Status.ERRO
        compra.erro = motivo
        compra.save(
            update_fields=["status", "erro", "reserva_devolvida", "atualizada_em"]
        )


# ===========================================================================
# ETAPA 1 - fila "pagamentos"
# ===========================================================================
# @shared_task registra a função como tarefa do Celery. base=TarefaCompra faz
# ela herdar o retry e o on_failure. Recebo só o id (texto), não o objeto,
# porque a mensagem vai serializada em JSON pelo RabbitMQ.
@shared_task(base=TarefaCompra)
def processar_pagamento(compra_id):
    # Sorteio o resultado logo no início (antes de mexer no banco)
    resultado = _sortear_resultado()

    # 1) Marca a compra como em processamento (transação curta).
    # PROCESSANDO_PAGAMENTO também é aceito: é a mensagem reentregue de um
    # worker que caiu no meio do processamento.
    with transaction.atomic():
        # Trava a linha da compra pra duas execuções não mexerem nela juntas
        compra = Compra.objects.select_for_update().get(pk=compra_id)
        if compra.status not in (
            Compra.Status.AGUARDANDO_PAGAMENTO,
            Compra.Status.PROCESSANDO_PAGAMENTO,
        ):
            # Qualquer outro status = já passou dessa etapa. Ignoro a mensagem
            # (o return termina a tarefa com sucesso e a mensagem recebe ACK).
            logger.warning(
                "[pagamentos] compra %s ignorada: status %s",
                compra_id,
                compra.status,
            )
            return
        compra.status = Compra.Status.PROCESSANDO_PAGAMENTO
        # atualizada_em entra no update_fields porque o auto_now só é
        # aplicado nos campos que estão sendo salvos
        compra.save(update_fields=["status", "atualizada_em"])
        # get_or_create: busca o pagamento; se não existir, cria com os defaults.
        # Se a mensagem for reentregue, ele só encontra o que já existe.
        Pagamento.objects.get_or_create(
            compra=compra, defaults={"status": Pagamento.Status.PROCESSANDO}
        )

    # 2) Simula o tempo de processamento, fora de qualquer transação
    # random.uniform(5, 10) -> número decimal aleatório entre 5 e 10 segundos
    time.sleep(
        random.uniform(settings.PAGAMENTO_ATRASO_MIN, settings.PAGAMENTO_ATRASO_MAX)
    )

    # Ponto onde pode dar falha simulada -> FalhaTemporaria -> retry
    _simular_falha("pagamento")

    # 3) Grava o resultado
    with transaction.atomic():
        # Busco de novo e travo, porque a compra pode ter mudado durante o sleep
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
            # Encadeamento: publica a próxima etapa na fila "ingressos", mas só
            # depois do commit (mesmo motivo do services.py: a próxima tarefa
            # tem que encontrar o PAGAMENTO_APROVADO já gravado).
            transaction.on_commit(lambda: emitir_ingressos.delay(str(compra.pk)))
        else:
            # Recusado: devolvo os ingressos reservados pro evento e encerro.
            # Não publico mais nada, o fluxo para aqui.
            _devolver_reserva(compra)
            compra.status = Compra.Status.PAGAMENTO_RECUSADO
            compra.save(
                update_fields=["status", "reserva_devolvida", "atualizada_em"]
            )

    # resultado.name -> "APROVADO" ou "RECUSADO"
    logger.info("[pagamentos] compra %s -> %s", compra_id, resultado.name)


# ===========================================================================
# ETAPA 2 - fila "ingressos"
# ===========================================================================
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
        # range(1, quantidade + 1) -> 1, 2, ..., quantidade (o fim não entra)
        for numero in range(1, compra.quantidade + 1):
            # get_or_create pelo par (compra, numero): se o ingresso 2 já foi
            # criado numa execução anterior, ele só é encontrado, não duplicado.
            # O "codigo" (UUID) é gerado sozinho pelo default do model.
            Ingresso.objects.get_or_create(
                compra=compra,
                numero=numero,
                defaults={
                    "evento": compra.evento,
                    "nome_cliente": compra.nome_cliente,
                    "emitido_em": timezone.now(),
                },
            )
        # Conferência de segurança: a quantidade de ingressos tem que bater
        # com a quantidade comprada. Se não bater, lanço erro (e como é
        # RuntimeError, não está no autoretry_for: vai direto pro on_failure).
        total = Ingresso.objects.filter(compra=compra).count()
        if total != compra.quantidade:
            raise RuntimeError(
                f"Compra {compra_id}: {total} ingresso(s) para {compra.quantidade} comprado(s)."
            )
        compra.status = Compra.Status.AGUARDANDO_NOTIFICACAO
        compra.save(update_fields=["status", "atualizada_em"])
        # Publica a última etapa na fila "notificacoes" após o commit
        transaction.on_commit(lambda: enviar_notificacao.delay(str(compra.pk)))

    logger.info(
        "[ingressos] compra %s -> %s ingresso(s) emitido(s)",
        compra_id,
        compra.quantidade,
    )


# ===========================================================================
# ETAPA 3 - fila "notificacoes"
# ===========================================================================
@shared_task(base=TarefaCompra)
def enviar_notificacao(compra_id):
    # Aqui não tem sleep, então a falha simulada já vem no começo
    _simular_falha("notificacao")

    with transaction.atomic():
        # select_related("evento"): já traz o evento no mesmo SELECT (JOIN),
        # porque vou usar compra.evento.nome na mensagem. Evita uma 2ª consulta.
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
        # get_or_create devolve uma tupla (objeto, criou?). O "_" é porque eu
        # não preciso do booleano.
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

        # Fim do fluxo: compra concluída
        compra.status = Compra.Status.CONCLUIDO
        compra.save(update_fields=["status", "atualizada_em"])

    logger.info("[notificacoes] compra %s -> CONCLUIDO", compra_id)