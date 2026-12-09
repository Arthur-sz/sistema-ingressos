"""Testes dos cenários obrigatórios que podem ser automatizados.

Worker desligado/reiniciado/interrompido, múltiplos consumidores e pico de
demanda são demonstrados com Docker (roteiro no README).

Rodar: docker compose exec web python manage.py test
"""
from unittest import mock, skipUnless

from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from config.celery import app
from .models import Compra, Evento, Ingresso, Notificacao, Pagamento
from .services import CompraInvalida, registrar_compra, simular_compras
from . import tasks

RAPIDO = dict(
    PAGAMENTO_ATRASO_MIN=0,
    PAGAMENTO_ATRASO_MAX=0,
    EMISSAO_ATRASO_MIN=0,
    EMISSAO_ATRASO_MAX=0,
    SIMULAR_FALHA_TAXA=0,
    PAGAMENTO_RESULTADO_FORCADO="APROVADO",
)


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


@override_settings(**RAPIDO)
class FluxoTests(TestCase):
    """Executa as tarefas na hora (sem broker) para validar as regras."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        app.conf.task_always_eager = True

    @classmethod
    def tearDownClass(cls):
        app.conf.task_always_eager = False
        super().tearDownClass()

    def setUp(self):
        self.evento = criar_evento(10)

    def comprar(self, quantidade=2):
        # Executa o on_commit, que publica (aqui: roda) a cadeia de tarefas
        with self.captureOnCommitCallbacks(execute=True):
            compra = registrar_compra(self.evento.pk, "Ana", "ana@example.com", quantidade)
        compra.refresh_from_db()
        self.evento.refresh_from_db()
        return compra

    def test_pagamento_aprovado_conclui_e_emite_ingressos(self):
        compra = self.comprar(3)
        self.assertEqual(compra.status, Compra.Status.CONCLUIDO)
        self.assertEqual(compra.valor_total, 150)
        self.assertEqual(compra.pagamento.status, Pagamento.Status.APROVADO)
        self.assertEqual(compra.ingressos.count(), 3)
        self.assertEqual(compra.notificacao.status, Notificacao.Status.ENVIADA)
        self.assertEqual(self.evento.quantidade_disponivel, 7)

    @override_settings(PAGAMENTO_RESULTADO_FORCADO="RECUSADO")
    def test_pagamento_recusado_libera_reserva(self):
        compra = self.comprar(3)
        self.assertEqual(compra.status, Compra.Status.PAGAMENTO_RECUSADO)
        self.assertTrue(compra.reserva_devolvida)
        self.assertEqual(compra.ingressos.count(), 0)
        self.assertEqual(self.evento.quantidade_disponivel, 10)

    def test_nao_vende_alem_da_disponibilidade(self):
        self.comprar(8)
        with self.assertRaises(CompraInvalida):
            self.comprar(3)
        self.assertEqual(self.evento.quantidade_disponivel, 2)

    def test_reprocessamento_nao_duplica_registros(self):
        compra = self.comprar(2)
        for tarefa in (tasks.processar_pagamento, tasks.emitir_ingressos, tasks.enviar_notificacao):
            tarefa(str(compra.pk))
        self.assertEqual(Pagamento.objects.filter(compra=compra).count(), 1)
        self.assertEqual(Ingresso.objects.filter(compra=compra).count(), 2)
        self.assertEqual(Notificacao.objects.filter(compra=compra).count(), 1)
        self.evento.refresh_from_db()
        self.assertEqual(self.evento.quantidade_disponivel, 8)

    @override_settings(PAGAMENTO_RESULTADO_FORCADO="RECUSADO")
    def test_reserva_devolvida_uma_unica_vez(self):
        compra = self.comprar(4)
        tasks.processar_pagamento(str(compra.pk))
        self.evento.refresh_from_db()
        self.assertEqual(self.evento.quantidade_disponivel, 10)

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

    def test_falha_temporaria_gera_nova_tentativa(self):
        falhas = [tasks.FalhaTemporaria("simulada"), None, None, None]
        with mock.patch("vendas.tasks._simular_falha", side_effect=falhas) as simular:
            compra = self.comprar(1)
        self.assertEqual(compra.status, Compra.Status.CONCLUIDO)
        self.assertEqual(simular.call_count, 4)  # pagamento 2x, emissão, notificação

    @override_settings(SIMULAR_FALHA_TAXA=1)
    def test_falhas_esgotadas_marcam_erro_e_devolvem_reserva(self):
        with mock.patch("vendas.tasks._simular_falha", wraps=tasks._simular_falha) as simular:
            compra = self.comprar(2)
        self.assertEqual(simular.call_count, 4)  # 1 tentativa + 3 novas
        self.assertEqual(compra.status, Compra.Status.ERRO)
        self.assertIn("falha simulada", compra.erro)
        self.assertEqual(self.evento.quantidade_disponivel, 10)


class ComunicacaoAssincronaTests(TestCase):
    def test_resposta_http_sem_aguardar_processamento(self):
        evento = criar_evento(5)
        with mock.patch("vendas.services.processar_pagamento.delay") as publicar:
            with self.captureOnCommitCallbacks(execute=True):
                resposta = self.client.post(
                    reverse("comprar", args=[evento.pk]),
                    {"nome_cliente": "Ana", "email_cliente": "ana@example.com", "quantidade": 2},
                )
        compra = Compra.objects.get()
        self.assertRedirects(resposta, reverse("compra_detalhe", args=[compra.pk]))
        # A resposta saiu com a compra ainda aguardando: o pagamento só foi publicado
        self.assertEqual(compra.status, Compra.Status.AGUARDANDO_PAGAMENTO)
        publicar.assert_called_once_with(str(compra.pk))

        dados = self.client.get(reverse("compra_status", args=[compra.pk])).json()
        self.assertEqual(dados["status"], "AGUARDANDO_PAGAMENTO")
        self.assertFalse(dados["finalizada"])


@skipUnless(connection.vendor == "postgresql", "o travamento de linha exige PostgreSQL")
class ComprasSimultaneasTests(TransactionTestCase):
    def test_compras_simultaneas_respeitam_disponibilidade(self):
        evento = criar_evento(30)
        with mock.patch("vendas.services.processar_pagamento.delay"):
            compras = simular_compras(evento.pk, 100, threads=20)
        evento.refresh_from_db()
        self.assertEqual(len(compras), 30)
        self.assertEqual(Compra.objects.count(), 30)
        self.assertEqual(evento.quantidade_disponivel, 0)
