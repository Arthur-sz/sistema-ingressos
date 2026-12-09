# Comando próprio do manage.py (teste de escalabilidade). O Django acha ele
# sozinho porque está em <app>/management/commands/ e o nome do arquivo vira
# o nome do comando. Uso assim:
#   docker compose exec web python manage.py simular_demanda 100 --evento 1
# Diferente do botão do dashboard, aqui eu fico ESPERANDO os workers
# processarem todos os pagamentos, pra medir a vazão (pagamentos/segundo)
# com 1 worker e depois com 3 (--scale worker_pagamentos=3).
import time

from django.core.management.base import BaseCommand, CommandError

from vendas.models import Compra, Evento, Pagamento
from vendas.services import simular_compras

# Status que significam "ainda não saiu da fila de pagamentos"
EM_PAGAMENTO = (Compra.Status.AGUARDANDO_PAGAMENTO, Compra.Status.PROCESSANDO_PAGAMENTO)


# A classe tem que se chamar Command e herdar de BaseCommand
class Command(BaseCommand):
    # Texto que aparece no "python manage.py help simular_demanda"
    help = (
        "Dispara N compras simultâneas e mede quanto tempo os workers de "
        "pagamento levam para consumir todas (teste de escalabilidade)."
    )

    # Define os argumentos da linha de comando (usa o argparse do Python)
    def add_arguments(self, parser):
        # Posicional (obrigatório): quantas compras
        parser.add_argument("quantidade", type=int, help="Número de solicitações (ex.: 10, 50, 100)")
        # Opções com --: o evento é obrigatório; o limite tem padrão de 1 hora
        parser.add_argument("--evento", type=int, required=True, help="ID do evento")
        parser.add_argument("--limite", type=int, default=3600, help="Tempo máximo de espera, em segundos")

    # handle é o que executa. Os argumentos chegam com os mesmos nomes acima.
    # **opcoes recebe as opções padrão do Django (verbosity etc.) que eu não uso.
    def handle(self, quantidade, evento, limite, **opcoes):
        # CommandError mostra a mensagem e encerra o comando com erro
        if not Evento.objects.filter(pk=evento).exists():
            raise CommandError(f"Evento {evento} não existe.")

        inicio = time.monotonic()
        # Registra as compras simultâneas (mesma função do dashboard)
        compras = simular_compras(evento, quantidade)
        ids = [c.pk for c in compras]
        # self.stdout.write é o print dos comandos do Django
        self.stdout.write(
            f"{quantidade} solicitações: {len(ids)} registradas em "
            f"{time.monotonic() - inicio:.2f}s, {quantidade - len(ids)} sem disponibilidade."
        )
        # Nenhuma registrada (evento esgotado): não tem o que esperar
        if not ids:
            return

        # Loop de espera: a cada 1 s conto quantas das MINHAS compras ainda
        # estão em pagamento, até zerar (ou estourar o limite de tempo)
        pendentes = len(ids)
        while pendentes:
            if time.monotonic() - inicio > limite:
                raise CommandError(f"Tempo limite atingido com {pendentes} pagamento(s) na fila.")
            time.sleep(1)
            # pk__in=ids -> WHERE id IN (...), status__in -> WHERE status IN (...)
            agora = Compra.objects.filter(pk__in=ids, status__in=EM_PAGAMENTO).count()
            # Só imprime quando o número muda, pra não poluir a saída
            if agora != pendentes:
                pendentes = agora
                # :6.1f -> largura 6 com 1 casa decimal (alinha a coluna)
                self.stdout.write(
                    f"  {time.monotonic() - inicio:6.1f}s  pagamentos pendentes: {pendentes}"
                )

        total = time.monotonic() - inicio
        # Tempo de espera de cada compra: do momento que foi criada até o
        # pagamento ser processado (tempo na fila + tempo de processamento).
        # total_seconds() converte o timedelta em segundos.
        espera = [
            (p.processado_em - p.compra.criada_em).total_seconds()
            for p in Pagamento.objects.filter(compra_id__in=ids, processado_em__isnull=False)
            .select_related("compra")
        ]
        # style.SUCCESS deixa o texto verde no terminal
        # Vazão = quantidade / tempo -> é o número que eu comparo entre 1 e 3 workers
        self.stdout.write(self.style.SUCCESS(
            f"Pagamentos processados: {len(ids)} em {total:.1f}s "
            f"({len(ids) / total:.2f} por segundo)"
        ))
        if espera:
            self.stdout.write(
                f"Tempo da compra até o pagamento: médio {sum(espera) / len(espera):.1f}s, "
                f"máximo {max(espera):.1f}s"
            )