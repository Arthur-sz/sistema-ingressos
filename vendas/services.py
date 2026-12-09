# Camada de serviço: aqui fica a REGRA DE NEGÓCIO da compra, separada da view.
# Separei porque a mesma função registrar_compra é usada pela view de compra,
# pela simulação do dashboard, pelo comando simular_demanda e pelos testes.
# Assim todo mundo passa pelas mesmas regras.

# ThreadPoolExecutor: roda funções em várias threads ao mesmo tempo
# (uso pra simular muitos clientes comprando simultaneamente)
from concurrent.futures import ThreadPoolExecutor

# connections: as conexões do Django com o banco (uma por thread)
# transaction: controle de transação (atomic, on_commit)
from django.db import connections, transaction

from .models import Compra, Evento
from .tasks import processar_pagamento


# Exceção própria pra quando uma regra de negócio é violada (sem estoque,
# evento inativo...). A view captura ela e mostra a mensagem no formulário.
class CompraInvalida(Exception):
    """Violação de uma regra de negócio ao registrar uma compra."""


def registrar_compra(evento_pk, nome_cliente, email_cliente, quantidade):
    # Validação básica antes de abrir transação (não adianta ir no banco à toa)
    if quantidade < 1:
        raise CompraInvalida("A quantidade deve ser de pelo menos 1.")

    # transaction.atomic(): tudo aqui dentro é uma transação só. Ou tudo é
    # gravado (commit) ou nada é (rollback, se der exceção no meio).
    with transaction.atomic():
        try:
            # select_for_update() = SELECT ... FOR UPDATE no PostgreSQL.
            # Trava a LINHA desse evento até a transação terminar. Se 100 pessoas
            # comprarem ao mesmo tempo, elas entram uma por vez aqui: a segunda
            # fica esperando a primeira terminar, e quando lê, já vê a
            # quantidade atualizada. É isso que impede vender mais ingressos do
            # que existem (o problema de "condição de corrida").
            evento = Evento.objects.select_for_update().get(pk=evento_pk)
        except Evento.DoesNotExist:
            raise CompraInvalida("Evento não encontrado.")

        # Regras de negócio: o evento tem que estar ativo e ter ingressos suficientes
        if evento.status != Evento.Status.ATIVO:
            raise CompraInvalida("Este evento não está disponível para compra.")
        if quantidade > evento.quantidade_disponivel:
            raise CompraInvalida(
                f"Só há {evento.quantidade_disponivel} ingresso(s) disponível(is)."
            )

        # Reserva: já tiro os ingressos do disponível no momento da compra,
        # antes do pagamento. Se o pagamento for recusado, devolvo depois
        # (_devolver_reserva no tasks.py).
        # update_fields: o UPDATE só mexe nessa coluna, não em todas.
        evento.quantidade_disponivel -= quantidade
        evento.save(update_fields=["quantidade_disponivel"])

        # Cria a compra com status padrão AGUARDANDO_PAGAMENTO.
        # objects.create() = instancia + save() numa linha só.
        compra = Compra.objects.create(
            evento=evento,
            nome_cliente=nome_cliente,
            email_cliente=email_cliente,
            quantidade=quantidade,
            valor_total=evento.valor_unitario * quantidade,
        )
        # Ponto CHAVE da mensageria:
        # .delay() publica uma mensagem na fila "pagamentos" do RabbitMQ e
        # retorna na hora, SEM esperar o pagamento ser processado. Quem processa
        # é o worker_pagamentos, em outro processo/container.
        # on_commit: só publica DEPOIS que a transação for gravada no banco.
        # Se eu publicasse antes, o worker podia pegar a mensagem e procurar
        # uma compra que ainda não existe no banco (ou que sofreu rollback).
        # lambda: porque on_commit recebe uma função pra chamar depois.
        # str(compra.pk): mando só o id como texto (UUID não é serializável em
        # JSON), e o worker busca o resto no banco.
        transaction.on_commit(lambda: processar_pagamento.delay(str(compra.pk)))
    # Quando sai do "with", acontece o commit e o lock do evento é liberado
    return compra


# Quantidades de compras que dá pra simular pelo dashboard (botões)
QUANTIDADES_SIMULACAO = (10, 50, 100)


def simular_compras(evento_pk, total, quantidade=1, threads=10):
    """Dispara `total` compras simultâneas pelas mesmas regras da compra normal.

    Devolve a lista de compras registradas; as recusadas por falta de
    disponibilidade ficam de fora.
    """

    # Função interna: uma compra simulada. O "i" é o número do cliente fake.
    def uma(i):
        try:
            return registrar_compra(
                evento_pk,
                f"Cliente simulado {i}",
                f"cliente{i}@example.com",
                quantidade,
            )
        except CompraInvalida:
            # Sem ingresso disponível: conta como recusada (None)
            return None
        finally:
            # finally roda sempre, dando certo ou erro.
            connections.close_all()  # cada thread abre a própria conexão
            # (O Django cria uma conexão por thread; se eu não fechar, sobram
            # conexões abertas no PostgreSQL.)

    # Pool de threads (10 por padrão): 10 compras rodando ao mesmo tempo.
    # pool.map chama uma(1), uma(2), ..., uma(total) distribuindo entre as
    # threads, e devolve os resultados na ordem. O "with" espera todas acabarem.
    with ThreadPoolExecutor(max_workers=threads) as pool:
        resultado = list(pool.map(uma, range(1, total + 1)))
    # List comprehension: fica só com as compras que deram certo
    return [compra for compra in resultado if compra is not None]
