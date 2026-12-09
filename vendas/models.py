import uuid
from django.db import models
from django.db.models import F, Q


class Evento(models.Model):
    class Status(models.TextChoices):
        ATIVO = "ATIVO", "Ativo"
        INATIVO = "INATIVO", "Inativo"

    nome = models.CharField(max_length=200)
    descricao = models.TextField()
    local = models.CharField(max_length=200)
    data_hora = models.DateTimeField()
    valor_unitario = models.DecimalField(max_digits=10, decimal_places=2)
    quantidade_total = models.PositiveIntegerField()
    quantidade_disponivel = models.PositiveIntegerField()
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.ATIVO
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(quantidade_disponivel__lte=F("quantidade_total")),
                name="evento_disponivel_lte_total",
            ),
        ]

    def __str__(self):
        return self.nome

class Compra(models.Model):
    class Status(models.TextChoices):
        AGUARDANDO_PAGAMENTO = "AGUARDANDO_PAGAMENTO", "Aguardando pagamento"
        PROCESSANDO_PAGAMENTO = "PROCESSANDO_PAGAMENTO", "Processando pagamento"
        PAGAMENTO_APROVADO = "PAGAMENTO_APROVADO", "Pagamento aprovado"
        PAGAMENTO_RECUSADO = "PAGAMENTO_RECUSADO", "Pagamento recusado"
        EMITINDO_INGRESSOS = "EMITINDO_INGRESSOS", "Emitindo ingressos"
        AGUARDANDO_NOTIFICACAO = "AGUARDANDO_NOTIFICACAO", "Aguardando notificação"
        CONCLUIDO = "CONCLUIDO", "Concluído"
        ERRO = "ERRO", "Erro"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    evento = models.ForeignKey(
        Evento, on_delete=models.PROTECT, related_name="compras"
    )
    nome_cliente = models.CharField(max_length=200)
    email_cliente = models.EmailField()
    quantidade = models.PositiveIntegerField()
    valor_total = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(
        max_length=30,
        choices=Status.choices,
        default=Status.AGUARDANDO_PAGAMENTO,
    )
    reserva_devolvida = models.BooleanField(default=False)
    erro = models.TextField(blank=True)
    criada_em = models.DateTimeField(auto_now_add=True)
    atualizada_em = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(quantidade__gte=1),
                name="compra_quantidade_gte_1",
            ),
        ]

    def __str__(self):
        return f"Compra {self.id} ({self.status})"


class Pagamento(models.Model):
    class Status(models.TextChoices):
        PROCESSANDO = "PROCESSANDO", "Processando"
        APROVADO = "APROVADO", "Aprovado"
        RECUSADO = "RECUSADO", "Recusado"

    compra = models.OneToOneField(
        Compra, on_delete=models.PROTECT, related_name="pagamento"
    )
    status = models.CharField(
        max_length=15, choices=Status.choices, default=Status.PROCESSANDO
    )
    processado_em = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Pagamento {self.status} da compra {self.compra_id}"


class Ingresso(models.Model):
    class Status(models.TextChoices):
        EMITIDO = "EMITIDO", "Emitido"
        CANCELADO = "CANCELADO", "Cancelado"

    codigo = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    compra = models.ForeignKey(
        Compra, on_delete=models.PROTECT, related_name="ingressos"
    )
    evento = models.ForeignKey(
        Evento, on_delete=models.PROTECT, related_name="ingressos"
    )
    nome_cliente = models.CharField(max_length=200)
    numero = models.PositiveIntegerField()
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.EMITIDO
    )
    emitido_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["compra", "numero"],
                name="ingresso_numero_unico_na_compra",
            ),
        ]

    def __str__(self):
        return f"Ingresso {self.codigo}"


class Notificacao(models.Model):
    class Status(models.TextChoices):
        PENDENTE = "PENDENTE", "Pendente"
        ENVIADA = "ENVIADA", "Enviada"
        FALHA = "FALHA", "Falha"

    compra = models.OneToOneField(
        Compra, on_delete=models.PROTECT, related_name="notificacao"
    )
    destinatario = models.EmailField()
    mensagem = models.TextField()
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PENDENTE
    )
    criada_em = models.DateTimeField(auto_now_add=True)
    enviada_em = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Notificação {self.status} da compra {self.compra_id}"