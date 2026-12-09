"""Testes dos cenários obrigatórios que podem ser automatizados.

Worker desligado/reiniciado/interrompido, múltiplos consumidores e pico de
demanda são demonstrados com Docker (roteiro no README).

Rodar: docker compose exec web python manage.py test
"""
# O Django cria um banco de TESTE separado (test_<nome>), roda os testes e
# apaga no final. Então os testes não sujam o meu banco de verdade.

# mock: substitui uma função por uma falsa durante o teste (pra eu controlar
# o que ela faz e contar quantas vezes foi chamada)
# skipUnless: pula o teste se a condição for falsa
from unittest import mock, skipUnless

from django.db import connection
# TestCase: cada teste roda dentro de uma transação que é desfeita no final
#   (rápido, banco limpo pra cada teste).
# TransactionTestCase: não embrulha em transação; precisa quando o teste usa
#   várias threads/conexões, porque cada thread tem que ver os commits das outras.
# override_settings: troca configurações do settings.py só durante o teste
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from config.celery import app
from .models import Compra, Evento, Ingresso, Notificacao, Pagamento
from .services import CompraInvalida, registrar_compra, simular_compras
from . import tasks

# Configurações pra os testes rodarem rápido e de forma previsível:
# sem os sleeps, sem falha aleatória e pagamento sempre aprovado.
# dict(...) = mesmo que {"PAGAMENTO_ATRASO_MIN": 0, ...}
RAPIDO = dict(
    PAGAMENTO_ATRASO_MIN=0,
    PAGAMENTO_ATRASO_MAX=0,
    EMISSAO_ATRASO_MIN=0,
    EMISSAO_ATRASO_MAX=0,
    SIMULAR_FALHA_TAXA=0,
    PAGAMENTO_RESULTADO_FORCADO="APROVADO",
)


# Função auxiliar pra criar um evento de teste com N ingressos
def criar_evento(disponivel=10):
    return Evento.objects.create(
        nome="Show",
        descricao="Teste",
        local="Arena",
        data_hora=timezone.now(),
        valor_unitario=50,
        quantidade_total=disponivel,
        quantidade_disponivel=disponivel,
    )


# **RAPIDO desempacota o dicionário como parâmetros nomeados
@override_settings(**RAPIDO)
class FluxoTests(TestCase):
    """Executa as tarefas na hora (sem broker) para validar as regras."""

    # setUpClass roda UMA vez antes de todos os testes da classe
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # task_always_eager: o .delay() executa a tarefa na hora, no mesmo
        # processo, sem passar pelo RabbitMQ. Assim eu testo a lógica do fluxo
        # inteiro sem precisar de broker nem de worker rodando.
        app.conf.task_always_eager = True

    # tearDownClass roda uma vez no final: desligo o modo eager pra não
    # afetar as outras classes de teste
    @classmethod
    def tearDownClass(cls):
        app.conf.task_always_eager = False
        super().tearDownClass()

    # setUp roda antes de CADA teste: evento novo com 10 ingressos
    def setUp(self):
        self.evento = criar_evento(10)

    # Auxiliar: faz uma compra e já roda o fluxo todo
    def comprar(self, quantidade=2):
        # Executa o on_commit, que publica (aqui: roda) a cadeia de tarefas
        # (Dentro do TestCase a transação nunca faz commit de verdade, então os
        # on_commit não disparariam sozinhos. O captureOnCommitCallbacks com
        # execute=True executa eles no final do bloco.)
        with self.captureOnCommitCallbacks(execute=True):
            compra = registrar_compra(self.evento.pk, "Ana", "ana@example.com", quantidade)
        # refresh_from_db: recarrega do banco, porque as tarefas alteraram
        # os registros e o objeto em memória está desatualizado
        compra.refresh_from_db()
        self.evento.refresh_from_db()
        return compra

    # Cenário: pagamento aprovado -> compra concluída com tudo gerado
    def test_pagamento_aprovado_conclui_e_emite_ingressos(self):
        compra = self.comprar(3)
        self.assertEqual(compra.status, Compra.Status.CONCLUIDO)
        self.assertEqual(compra.valor_total, 150)  # 3 x R$ 50
        self.assertEqual(compra.pagamento.status, Pagamento.Status.APROVADO)
        self.assertEqual(compra.ingressos.count(), 3)
        self.assertEqual(compra.notificacao.status, Notificacao.Status.ENVIADA)
        self.assertEqual(self.evento.quantidade_disponivel, 7)  # 10 - 3

    # Cenário: pagamento recusado -> reserva volta pro evento, sem ingressos
    # (o override aqui no método sobrescreve o da classe só pra esse teste)
    @override_settings(PAGAMENTO_RESULTADO_FORCADO="RECUSADO")
    def test_pagamento_recusado_libera_reserva(self):
        compra = self.comprar(3)
        self.assertEqual(compra.status, Compra.Status.PAGAMENTO_RECUSADO)
        self.assertTrue(compra.reserva_devolvida)
        self.assertEqual(compra.ingressos.count(), 0)
        self.assertEqual(self.evento.quantidade_disponivel, 10)

    # Cenário: não vender mais do que tem. Compra 8 de 10, depois tenta 3.
    def test_nao_vende_alem_da_disponibilidade(self):
        self.comprar(8)
        # assertRaises: o teste passa se a exceção for lançada dentro do bloco
        with self.assertRaises(CompraInvalida):
            self.comprar(3)
        self.assertEqual(self.evento.quantidade_disponivel, 2)

    # Cenário: reprocessamento. Depois da compra concluída, rodo as 3 tarefas
    # de novo na mão (como se as mensagens fossem reentregues) e confiro que
    # nada foi duplicado e o estoque não mudou.
    def test_reprocessamento_nao_duplica_registros(self):
        compra = self.comprar(2)
        for tarefa in (tasks.processar_pagamento, tasks.emitir_ingressos, tasks.enviar_notificacao):
            # Chamar a tarefa como função normal executa direto (sem fila)
            tarefa(str(compra.pk))
        self.assertEqual(Pagamento.objects.filter(compra=compra).count(), 1)
        self.assertEqual(Ingresso.objects.filter(compra=compra).count(), 2)
        self.assertEqual(Notificacao.objects.filter(compra=compra).count(), 1)
        self.evento.refresh_from_db()
        self.assertEqual(self.evento.quantidade_disponivel, 8)

    # Cenário: pagamento recusado processado duas vezes não devolve a reserva
    # duas vezes (senão ficaria 14 disponíveis em vez de 10)
    @override_settings(PAGAMENTO_RESULTADO_FORCADO="RECUSADO")
    def test_reserva_devolvida_uma_unica_vez(self):
        compra = self.comprar(4)
        tasks.processar_pagamento(str(compra.pk))
        self.evento.refresh_from_db()
        self.assertEqual(self.evento.quantidade_disponivel, 10)

    # Cenário: worker caiu no meio do pagamento. Eu monto no banco o estado
    # que ele teria deixado (PROCESSANDO_PAGAMENTO e Pagamento PROCESSANDO) e
    # rodo a tarefa de novo, como o RabbitMQ faria ao reentregar a mensagem.
    # A compra tem que terminar normalmente.
    def test_mensagem_reentregue_apos_queda_do_worker(self):
        # Estado deixado por um worker que caiu durante o pagamento
        compra = Compra.objects.create(
            evento=self.evento,
            nome_cliente="Ana",
            email_cliente="ana@example.com",
            quantidade=2,
            valor_total=100,
            status=Compra.Status.PROCESSANDO_PAGAMENTO,
        )
        Pagamento.objects.create(compra=compra)
        with self.captureOnCommitCallbacks(execute=True):
            tasks.processar_pagamento(str(compra.pk))
        compra.refresh_from_db()
        self.assertEqual(compra.status, Compra.Status.CONCLUIDO)
        self.assertEqual(compra.ingressos.count(), 2)

    # Cenário: falha temporária -> nova tentativa -> sucesso.
    # side_effect com lista: cada chamada do mock usa o próximo item. Se o
    # item for exceção, ele LANÇA; se for None, só retorna. Então a 1ª chamada
    # falha e as outras passam.
    def test_falha_temporaria_gera_nova_tentativa(self):
        falhas = [tasks.FalhaTemporaria("simulada"), None, None, None]
        with mock.patch("vendas.tasks._simular_falha", side_effect=falhas) as simular:
            compra = self.comprar(1)
        self.assertEqual(compra.status, Compra.Status.CONCLUIDO)
        self.assertEqual(simular.call_count, 4)  # pagamento 2x, emissão, notificação

    # Cenário: falha em todas as tentativas -> compra em ERRO e reserva devolvida.
    # SIMULAR_FALHA_TAXA=1 = falha 100% das vezes. O wraps faz o mock chamar a
    # função original (só pra eu conseguir contar as chamadas).
    @override_settings(SIMULAR_FALHA_TAXA=1)
    def test_falhas_esgotadas_marcam_erro_e_devolvem_reserva(self):
        with mock.patch("vendas.tasks._simular_falha", wraps=tasks._simular_falha) as simular:
            compra = self.comprar(2)
        self.assertEqual(simular.call_count, 4)  # 1 tentativa + 3 novas
        self.assertEqual(compra.status, Compra.Status.ERRO)
        self.assertIn("falha simulada", compra.erro)
        self.assertEqual(self.evento.quantidade_disponivel, 10)


# Aqui NÃO uso o modo eager: quero provar que a view responde sem esperar
# o processamento.
class ComunicacaoAssincronaTests(TestCase):
    def test_resposta_http_sem_aguardar_processamento(self):
        evento = criar_evento(5)
        # Troco o .delay() por um mock: a mensagem "é publicada" mas ninguém
        # processa. Assim confirmo que a view não fica esperando o pagamento.
        with mock.patch("vendas.services.processar_pagamento.delay") as publicar:
            with self.captureOnCommitCallbacks(execute=True):
                # self.client simula um navegador fazendo o POST no formulário
                resposta = self.client.post(
                    reverse("comprar", args=[evento.pk]),
                    {"nome_cliente": "Ana", "email_cliente": "ana@example.com", "quantidade": 2},
                )
        # .get() sem filtro: só existe uma compra no banco de teste
        compra = Compra.objects.get()
        # A view respondeu com redirect pra página de acompanhamento
        self.assertRedirects(resposta, reverse("compra_detalhe", args=[compra.pk]))
        # A resposta saiu com a compra ainda aguardando: o pagamento só foi publicado
        self.assertEqual(compra.status, Compra.Status.AGUARDANDO_PAGAMENTO)
        # E a mensagem foi publicada exatamente uma vez, com o id da compra
        publicar.assert_called_once_with(str(compra.pk))

        # O endpoint de status (usado pelo polling) também mostra "aguardando"
        dados = self.client.get(reverse("compra_status", args=[compra.pk])).json()
        self.assertEqual(dados["status"], "AGUARDANDO_PAGAMENTO")
        self.assertFalse(dados["finalizada"])


# Cenário: compras simultâneas. 100 compras de 1 ingresso, 20 threads, num
# evento com 30 ingressos -> tem que registrar exatamente 30 e zerar o estoque.
# Só roda no PostgreSQL, porque depende do select_for_update travar a linha.
@skipUnless(connection.vendor == "postgresql", "o travamento de linha exige PostgreSQL")
class ComprasSimultaneasTests(TransactionTestCase):
    def test_compras_simultaneas_respeitam_disponibilidade(self):
        evento = criar_evento(30)
        # Mock no .delay pra não publicar no RabbitMQ (só quero testar a reserva)
        with mock.patch("vendas.services.processar_pagamento.delay"):
            compras = simular_compras(evento.pk, 100, threads=20)
        evento.refresh_from_db()
        self.assertEqual(len(compras), 30)
        self.assertEqual(Compra.objects.count(), 30)
        self.assertEqual(evento.quantidade_disponivel, 0)
