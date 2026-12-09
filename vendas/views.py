# Views: funções que recebem a requisição HTTP (request) e devolvem uma
# resposta (HTML com render, redirect, ou JSON). Uso function-based views.
#
# Padrão que repito nas views com formulário:
#   GET  -> mostra o formulário vazio (ou preenchido, na edição)
#   POST -> valida; se válido salva e redireciona; se inválido mostra de novo
#           o form com os erros.
# Redirecionar depois do POST (padrão Post/Redirect/Get) evita que o F5
# reenvie o formulário e crie coisa duplicada.

# time: uso o time.monotonic() pra medir quanto tempo a simulação levou
import time

# messages: mensagens de aviso que aparecem na próxima página (o base.html mostra)
from django.contrib import messages
# @login_required: se não estiver logado, manda pro LOGIN_URL
from django.contrib.auth.decorators import login_required
from django.db import transaction
# Count e Q: pra fazer as contagens do dashboard direto no banco
from django.db.models import Count, Q
from django.http import JsonResponse
# get_object_or_404: busca no banco, e se não achar devolve página 404
# redirect: resposta 302 pra outra URL (aceita nome de rota)
# render: junta template + contexto (dicionário) e devolve o HTML
from django.shortcuts import get_object_or_404, redirect, render
# reverse: transforma nome de rota em URL (ex.: "compra_detalhe" -> /compras/<id>/)
from django.urls import reverse
from django.utils import timezone
# @require_POST: só aceita POST; GET recebe erro 405 (método não permitido)
from django.views.decorators.http import require_POST

from .forms import CompraForm, EventoForm
from .models import Compra, Evento, Ingresso, Pagamento
from .services import (
    QUANTIDADES_SIMULACAO,
    CompraInvalida,
    registrar_compra,
    simular_compras,
)


# ===========================================================================
# GERENCIAMENTO DE EVENTOS (CRUD, área com login)
# ===========================================================================

@login_required
def evento_lista(request):
    # Lista todos os eventos ordenados por data (crescente).
    # Isso é uma QuerySet "preguiçosa": a consulta só roda no template, no for.
    eventos = Evento.objects.order_by("data_hora")
    return render(request, "vendas/evento_lista.html", {"eventos": eventos})

@login_required
def evento_criar(request):
    if request.method == "POST":
        # Preenche o form com os dados enviados
        form = EventoForm(request.POST)
        if form.is_valid():
            # commit=False: monta o objeto mas ainda NÃO salva no banco,
            # porque eu preciso preencher a quantidade_disponivel antes
            # (ela não está no formulário).
            evento = form.save(commit=False)
            # Evento novo: tudo disponível
            evento.quantidade_disponivel = evento.quantidade_total
            evento.save()
            messages.success(request, "Evento cadastrado com sucesso.")
            return redirect("evento_lista")
    else:
        # GET: formulário vazio
        form = EventoForm()
    # Chega aqui no GET ou no POST inválido (aí o form vai com os erros)
    return render(
        request,
        "vendas/evento_form.html",
        {"form": form, "titulo": "Novo evento"},
    )

@login_required
def evento_editar(request, pk):
    if request.method == "POST":
        # Transação + select_for_update: travo o evento enquanto recalculo a
        # disponibilidade, pra uma compra não acontecer no meio da edição e
        # bagunçar a conta.
        with transaction.atomic():
            evento = get_object_or_404(Evento.objects.select_for_update(), pk=pk)
            # Guardo o total antigo ANTES do form, porque o is_valid() já
            # copia os dados novos pra dentro do objeto evento
            total_antigo = evento.quantidade_total
            # instance=evento: o form edita esse evento em vez de criar outro
            form = EventoForm(request.POST, instance=evento)
            if form.is_valid():
                # Recalcula o disponível somando a diferença do total.
                # Ex.: total 100, disponível 40 (60 vendidos). Mudo o total pra
                # 120 -> diferença +20 -> disponível 60. Se mudar pra 50 ->
                # diferença -50 -> disponível -10 -> não pode (já vendi 60).
                nova_disponivel = evento.quantidade_disponivel + (
                    form.cleaned_data["quantidade_total"] - total_antigo
                )
                if nova_disponivel < 0:
                    # add_error coloca o erro embaixo do campo, como se fosse
                    # uma validação do próprio form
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
        # GET: form preenchido com os dados atuais do evento
        evento = get_object_or_404(Evento, pk=pk)
        form = EventoForm(instance=evento)
    return render(
        request,
        "vendas/evento_form.html",
        {"form": form, "titulo": "Editar evento"},
    )

@login_required
def evento_excluir(request, pk):
    # Busca pra mostrar a página de confirmação (e dar 404 se não existir)
    evento = get_object_or_404(Evento, pk=pk)
    if request.method == "POST":
        with transaction.atomic():
            # Busco de novo travando, pra ninguém comprar entre a minha
            # verificação de "tem compras?" e o delete
            evento = get_object_or_404(Evento.objects.select_for_update(), pk=pk)
            # evento.compras existe por causa do related_name="compras".
            # .exists() é mais leve que .count(), só pergunta se tem alguma.
            if evento.compras.exists():
                # Evento com compras não pode ser apagado (preservo o histórico;
                # e o on_delete=PROTECT também impediria). A saída é inativar.
                messages.error(
                    request,
                    "Este evento possui compras e não pode ser excluído.",
                )
                return redirect("evento_excluir", pk=pk)
            evento.delete()
        messages.success(request, "Evento excluído com sucesso.")
        return redirect("evento_lista")
    # GET: página de confirmação. Mando o total de compras pro template
    # decidir se mostra o botão de excluir ou o de inativar.
    return render(
        request,
        "vendas/evento_excluir.html",
        {"evento": evento, "total_compras": evento.compras.count()},
    )


# Dois decorators empilhados: na hora da requisição o de CIMA roda primeiro.
# Então: não logado -> vai pro login; logado mas com GET -> erro 405.
@login_required
@require_POST
def evento_inativar(request, pk):
    # Inativar = tirar o evento da loja sem apagar (alternativa à exclusão)
    evento = get_object_or_404(Evento, pk=pk)
    evento.status = Evento.Status.INATIVO
    evento.save(update_fields=["status"])
    messages.success(request, "Evento inativado com sucesso.")
    return redirect("evento_lista")


# ===========================================================================
# LOJA E COMPRA (área pública, sem login)
# ===========================================================================

def eventos_disponiveis(request):
    # Só mostra na loja o que dá pra comprar: ativo e com ingresso sobrando.
    # quantidade_disponivel__gt=0 -> "__gt" é "greater than" (maior que) -> WHERE ... > 0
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
                # **form.cleaned_data desempacota o dicionário em parâmetros:
                # nome_cliente=..., email_cliente=..., quantidade=...
                # Essa chamada é RÁPIDA: só reserva, cria a compra e publica a
                # mensagem. Não espera o pagamento (isso é a comunicação assíncrona).
                compra = registrar_compra(evento.pk, **form.cleaned_data)
            except CompraInvalida as erro:
                # add_error(None, ...) = erro geral do formulário, não de um campo
                form.add_error(None, str(erro))
            else:
                # else do try: só roda se NÃO deu exceção.
                # Manda o cliente pra página de acompanhamento na hora.
                return redirect("compra_detalhe", pk=compra.pk)
    else:
        form = CompraForm()
    return render(request, "vendas/comprar.html", {"form": form, "evento": evento})


# Status em que a compra não muda mais. Uso pra parar o polling na página do
# cliente e pra contar as "pendentes" no dashboard. É um set ({}) porque
# o teste "in" num set é rápido.
STATUS_FINAIS = {
    Compra.Status.CONCLUIDO,
    Compra.Status.PAGAMENTO_RECUSADO,
    Compra.Status.ERRO,
}


def compra_detalhe(request, pk):
    # select_related("evento"): traz o evento junto (JOIN), porque o template
    # mostra compra.evento.nome. Evita uma consulta a mais.
    compra = get_object_or_404(Compra.objects.select_related("evento"), pk=pk)
    return render(
        request,
        "vendas/compra_detalhe.html",
        # "finalizada" decide no template se coloca o JavaScript de atualização
        {"compra": compra, "finalizada": compra.status in STATUS_FINAIS},
    )


# ===========================================================================
# DASHBOARD E SIMULAÇÃO DE DEMANDA (área com login)
# ===========================================================================

@login_required
def dashboard(request):
    # A página em si só manda os eventos ativos (pro <select> da simulação) e
    # as quantidades dos botões. Os números são carregados pelo JavaScript
    # chamando o dashboard_dados.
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
    # Valida os dados do POST "na mão" (não usei form aqui):
    # KeyError -> campo não veio; ValueError -> não é número;
    # DoesNotExist -> evento não existe.
    try:
        total = int(request.POST["total"])
        evento = Evento.objects.get(pk=int(request.POST["evento"]))
    except (KeyError, ValueError, Evento.DoesNotExist):
        messages.error(request, "Escolha um evento e uma quantidade válidos.")
        return redirect("dashboard")
    # Só aceito 10, 50 ou 100 (alguém podia mandar 1000000 alterando o HTML)
    if total not in QUANTIDADES_SIMULACAO:
        messages.error(request, "Quantidade de solicitações inválida.")
        return redirect("dashboard")

    # monotonic: relógio que só anda pra frente (não é afetado se mudarem a
    # hora do sistema), o certo pra medir duração
    inicio = time.monotonic()
    # Dispara as compras simultâneas. Isso só mede o tempo de REGISTRAR; o
    # processamento continua nos workers e eu acompanho no dashboard/RabbitMQ.
    registradas = simular_compras(evento.pk, total)
    segundos = time.monotonic() - inicio
    # :.2f -> formata com 2 casas decimais
    messages.success(
        request,
        f"{total} solicitações para {evento.nome} em {segundos:.2f}s: "
        f"{len(registradas)} registradas, {total - len(registradas)} recusadas "
        "por falta de disponibilidade.",
    )
    return redirect("dashboard")


@login_required
def dashboard_dados(request):
    # Devolve JSON com os totais e as últimas compras. O JS do dashboard
    # chama isso a cada 2 s (polling).
    S = Compra.Status  # apelido só pra encurtar as linhas
    # aggregate + Count(filter=...): faz TODAS as contagens numa consulta só
    # (SELECT COUNT(*) FILTER (WHERE ...), ...), em vez de 4 consultas.
    # ~Q(...) = NÃO (negação): pendentes = status que não é final.
    totais = Compra.objects.aggregate(
        compras=Count("pk"),
        pendentes=Count("pk", filter=~Q(status__in=STATUS_FINAIS)),
        concluidas=Count("pk", filter=Q(status=S.CONCLUIDO)),
        falhas=Count("pk", filter=Q(status=S.ERRO)),
    )
    # update junta no mesmo dicionário as contagens dos pagamentos
    totais.update(
        Pagamento.objects.aggregate(
            pagamentos_aprovados=Count("pk", filter=Q(status=Pagamento.Status.APROVADO)),
            pagamentos_recusados=Count("pk", filter=Q(status=Pagamento.Status.RECUSADO)),
        )
    )
    totais["eventos"] = Evento.objects.count()
    totais["ingressos"] = Ingresso.objects.filter(status=Ingresso.Status.EMITIDO).count()

    # "-criada_em" = ordem decrescente (mais recente primeiro); [:100] vira LIMIT 100
    compras = Compra.objects.select_related("evento").order_by("-criada_em")[:100]
    # JsonResponse converte o dicionário Python em JSON
    return JsonResponse(
        {
            "totais": totais,
            # List comprehension montando um dicionário por compra
            "compras": [
                {
                    # str() porque UUID não é serializável em JSON
                    "id": str(c.pk),
                    "url": reverse("compra_detalhe", args=[c.pk]),
                    "evento": c.evento.nome,
                    "cliente": c.nome_cliente,
                    "quantidade": c.quantidade,
                    "status": c.status,
                    # get_status_display(): método que o Django cria sozinho
                    # pra campos com choices; devolve o texto bonito ("Concluído")
                    "status_display": c.get_status_display(),
                    # localtime converte de UTC pro fuso de São Paulo
                    "atualizada_em": timezone.localtime(c.atualizada_em).strftime(
                        "%d/%m %H:%M:%S"
                    ),
                }
                for c in compras
            ],
        }
    )


def compra_status(request, pk):
    # JSON com o status atual da compra e os ingressos. A página
    # compra_detalhe chama isso a cada 2 s até a compra finalizar.
    # Sem login: quem tem o link (UUID) da compra pode acompanhar.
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
                    # isoformat: data no formato padrão ISO 8601, ex.:
                    # "2026-12-10T23:00:00+00:00" (vem em UTC, como está no banco)
                    "emitido_em": i.emitido_em.isoformat(),
                }
                for i in compra.ingressos.order_by("numero")
            ],
        }
    )