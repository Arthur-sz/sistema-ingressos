from django.db import transaction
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
        from django.db import transaction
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