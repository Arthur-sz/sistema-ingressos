import time

from django.core.management.base import BaseCommand, CommandError

from vendas.models import Compra, Evento, Pagamento
from vendas.services import simular_compras

EM_PAGAMENTO = (Compra.Status.AGUARDANDO_PAGAMENTO, Compra.Status.PROCESSANDO_PAGAMENTO)


class Command(BaseCommand):
    help = (
        "Dispara N compras simultâneas e mede quanto tempo os workers de "
        "pagamento levam para consumir todas (teste de escalabilidade)."
    )

    def add_arguments(self, parser):
        parser.add_argument("quantidade", type=int, help="Número de solicitações (ex.: 10, 50, 100)")
        parser.add_argument("--evento", type=int, required=True, help="ID do evento")
        parser.add_argument("--limite", type=int, default=3600, help="Tempo máximo de espera, em segundos")

    def handle(self, quantidade, evento, limite, **opcoes):
        if not Evento.objects.filter(pk=evento).exists():
            raise CommandError(f"Evento {evento} não existe.")

        inicio = time.monotonic()
        compras = simular_compras(evento, quantidade)
        ids = [c.pk for c in compras]
        self.stdout.write(
            f"{quantidade} solicitações: {len(ids)} registradas em "
            f"{time.monotonic() - inicio:.2f}s, {quantidade - len(ids)} sem disponibilidade."
        )
        if not ids:
            return

        pendentes = len(ids)
        while pendentes:
            if time.monotonic() - inicio > limite:
                raise CommandError(f"Tempo limite atingido com {pendentes} pagamento(s) na fila.")
            time.sleep(1)
            agora = Compra.objects.filter(pk__in=ids, status__in=EM_PAGAMENTO).count()
            if agora != pendentes:
                pendentes = agora
                self.stdout.write(
                    f"  {time.monotonic() - inicio:6.1f}s  pagamentos pendentes: {pendentes}"
                )

        total = time.monotonic() - inicio
        espera = [
            (p.processado_em - p.compra.criada_em).total_seconds()
            for p in Pagamento.objects.filter(compra_id__in=ids, processado_em__isnull=False)
            .select_related("compra")
        ]
        self.stdout.write(self.style.SUCCESS(
            f"Pagamentos processados: {len(ids)} em {total:.1f}s "
            f"({len(ids) / total:.2f} por segundo)"
        ))
        if espera:
            self.stdout.write(
                f"Tempo da compra até o pagamento: médio {sum(espera) / len(espera):.1f}s, "
                f"máximo {max(espera):.1f}s"
            )
