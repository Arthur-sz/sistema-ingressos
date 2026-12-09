import time

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import CompraForm, EventoForm
from .models import Compra, Evento, Ingresso, Pagamento
from .services import (
    QUANTIDADES_SIMULACAO,
    CompraInvalida,
    registrar_compra,
    simular_compras,
)


@login_required
def evento_lista(request):
    eventos = Evento.objects.order_by("data_hora")
    return render(request, "vendas/evento_lista.html", {"eventos": eventos})

@login_required
def evento_criar(request):
    if request.method == "POST":
        form = EventoForm(request.POST)
        if form.is_valid():
            evento = form.save(commit=False)
            evento.quantidade_disponivel = evento.quantidade_total
            evento.save()
            messages.success(request, "Evento cadastrado com sucesso.")
            return redirect("evento_lista")
    else:
        form = EventoForm()
    return render(
        request,
        "vendas/evento_form.html",
        {"form": form, "titulo": "Novo evento"},
    )

@login_required
def evento_editar(request, pk):
    if request.method == "POST":
        with transaction.atomic():
            evento = get_object_or_404(Evento.objects.select_for_update(), pk=pk)
            total_antigo = evento.quantidade_total
            form = EventoForm(request.POST, instance=evento)
            if form.is_valid():
                nova_disponivel = evento.quantidade_disponivel + (
                    form.cleaned_data["quantidade_total"] - total_antigo
                )
                if nova_disponivel < 0:
                    form.add_error(
                        "quantidade_total",
                        "Já há mais ingressos reservados do que este total.",
                    )
                else:
                    evento = form.save(commit=False)
                    evento.quantidade_disponivel = nova_disponivel
                    evento.save()
                    messages.success(request, "Evento atualizado com sucesso.")
                    return redirect("evento_lista")
    else:
        evento = get_object_or_404(Evento, pk=pk)
        form = EventoForm(instance=evento)
    return render(
        request,
        "vendas/evento_form.html",
        {"form": form, "titulo": "Editar evento"},
    )

@login_required
def evento_excluir(request, pk):
    evento = get_object_or_404(Evento, pk=pk)
    if request.method == "POST":
        with transaction.atomic():
            evento = get_object_or_404(Evento.objects.select_for_update(), pk=pk)
            if evento.compras.exists():
                messages.error(
                    request,
                    "Este evento possui compras e não pode ser excluído.",
                )
                return redirect("evento_excluir", pk=pk)
            evento.delete()
        messages.success(request, "Evento excluído com sucesso.")
        return redirect("evento_lista")
    return render(
        request,
        "vendas/evento_excluir.html",
        {"evento": evento, "total_compras": evento.compras.count()},
    )


@login_required
@require_POST
def evento_inativar(request, pk):
    evento = get_object_or_404(Evento, pk=pk)
    evento.status = Evento.Status.INATIVO
    evento.save(update_fields=["status"])
    messages.success(request, "Evento inativado com sucesso.")
    return redirect("evento_lista")

def eventos_disponiveis(request):
    eventos = Evento.objects.filter(
        status=Evento.Status.ATIVO, quantidade_disponivel__gt=0
    ).order_by("data_hora")
    return render(request, "vendas/eventos_disponiveis.html", {"eventos": eventos})


def comprar(request, evento_pk):
    evento = get_object_or_404(Evento, pk=evento_pk)
    if request.method == "POST":
        form = CompraForm(request.POST)
        if form.is_valid():
            try:
                compra = registrar_compra(evento.pk, **form.cleaned_data)
            except CompraInvalida as erro:
                form.add_error(None, str(erro))
            else:
                return redirect("compra_detalhe", pk=compra.pk)
    else:
        form = CompraForm()
    return render(request, "vendas/comprar.html", {"form": form, "evento": evento})


STATUS_FINAIS = {
    Compra.Status.CONCLUIDO,
    Compra.Status.PAGAMENTO_RECUSADO,
    Compra.Status.ERRO,
}


def compra_detalhe(request, pk):
    compra = get_object_or_404(Compra.objects.select_related("evento"), pk=pk)
    return render(
        request,
        "vendas/compra_detalhe.html",
        {"compra": compra, "finalizada": compra.status in STATUS_FINAIS},
    )


@login_required
def dashboard(request):
    return render(
        request,
        "vendas/dashboard.html",
        {
            "eventos": Evento.objects.filter(status=Evento.Status.ATIVO).order_by("nome"),
            "quantidades": QUANTIDADES_SIMULACAO,
        },
    )


@login_required
@require_POST
def simular_demanda(request):
    try:
        total = int(request.POST["total"])
        evento = Evento.objects.get(pk=int(request.POST["evento"]))
    except (KeyError, ValueError, Evento.DoesNotExist):
        messages.error(request, "Escolha um evento e uma quantidade válidos.")
        return redirect("dashboard")
    if total not in QUANTIDADES_SIMULACAO:
        messages.error(request, "Quantidade de solicitações inválida.")
        return redirect("dashboard")

    inicio = time.monotonic()
    registradas = simular_compras(evento.pk, total)
    segundos = time.monotonic() - inicio
    messages.success(
        request,
        f"{total} solicitações para {evento.nome} em {segundos:.2f}s: "
        f"{len(registradas)} registradas, {total - len(registradas)} recusadas "
        "por falta de disponibilidade.",
    )
    return redirect("dashboard")


@login_required
def dashboard_dados(request):
    S = Compra.Status
    totais = Compra.objects.aggregate(
        compras=Count("pk"),
        pendentes=Count("pk", filter=~Q(status__in=STATUS_FINAIS)),
        concluidas=Count("pk", filter=Q(status=S.CONCLUIDO)),
        falhas=Count("pk", filter=Q(status=S.ERRO)),
    )
    totais.update(
        Pagamento.objects.aggregate(
            pagamentos_aprovados=Count("pk", filter=Q(status=Pagamento.Status.APROVADO)),
            pagamentos_recusados=Count("pk", filter=Q(status=Pagamento.Status.RECUSADO)),
        )
    )
    totais["eventos"] = Evento.objects.count()
    totais["ingressos"] = Ingresso.objects.filter(status=Ingresso.Status.EMITIDO).count()

    compras = Compra.objects.select_related("evento").order_by("-criada_em")[:100]
    return JsonResponse(
        {
            "totais": totais,
            "compras": [
                {
                    "id": str(c.pk),
                    "url": reverse("compra_detalhe", args=[c.pk]),
                    "evento": c.evento.nome,
                    "cliente": c.nome_cliente,
                    "quantidade": c.quantidade,
                    "status": c.status,
                    "status_display": c.get_status_display(),
                    "atualizada_em": timezone.localtime(c.atualizada_em).strftime(
                        "%d/%m %H:%M:%S"
                    ),
                }
                for c in compras
            ],
        }
    )


def compra_status(request, pk):
    compra = get_object_or_404(Compra, pk=pk)
    return JsonResponse(
        {
            "status": compra.status,
            "status_display": compra.get_status_display(),
            "finalizada": compra.status in STATUS_FINAIS,
            "ingressos": [
                {
                    "codigo": str(i.codigo),
                    "numero": i.numero,
                    "status": i.get_status_display(),
                    "emitido_em": i.emitido_em.isoformat(),
                }
                for i in compra.ingressos.order_by("numero")
            ],
        }
    )