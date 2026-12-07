from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from .forms import EventoForm
from .models import Evento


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