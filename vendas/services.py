from concurrent.futures import ThreadPoolExecutor

from django.db import connections, transaction

from .models import Compra, Evento
from .tasks import processar_pagamento


class CompraInvalida(Exception):
    """Violação de uma regra de negócio ao registrar uma compra."""


def registrar_compra(evento_pk, nome_cliente, email_cliente, quantidade):
    if quantidade < 1:
        raise CompraInvalida("A quantidade deve ser de pelo menos 1.")

    with transaction.atomic():
        try:
            evento = Evento.objects.select_for_update().get(pk=evento_pk)
        except Evento.DoesNotExist:
            raise CompraInvalida("Evento não encontrado.")

        if evento.status != Evento.Status.ATIVO:
            raise CompraInvalida("Este evento não está disponível para compra.")
        if quantidade > evento.quantidade_disponivel:
            raise CompraInvalida(
                f"Só há {evento.quantidade_disponivel} ingresso(s) disponível(is)."
            )

        evento.quantidade_disponivel -= quantidade
        evento.save(update_fields=["quantidade_disponivel"])

        compra = Compra.objects.create(
            evento=evento,
            nome_cliente=nome_cliente,
            email_cliente=email_cliente,
            quantidade=quantidade,
            valor_total=evento.valor_unitario * quantidade,
        )
        transaction.on_commit(lambda: processar_pagamento.delay(str(compra.pk)))
    return compra


QUANTIDADES_SIMULACAO = (10, 50, 100)


def simular_compras(evento_pk, total, quantidade=1, threads=10):
    """Dispara `total` compras simultâneas pelas mesmas regras da compra normal.

    Devolve a lista de compras registradas; as recusadas por falta de
    disponibilidade ficam de fora.
    """

    def uma(i):
        try:
            return registrar_compra(
                evento_pk,
                f"Cliente simulado {i}",
                f"cliente{i}@example.com",
                quantidade,
            )
        except CompraInvalida:
            return None
        finally:
            connections.close_all()  # cada thread abre a própria conexão

    with ThreadPoolExecutor(max_workers=threads) as pool:
        resultado = list(pool.map(uma, range(1, total + 1)))
    return [compra for compra in resultado if compra is not None]
