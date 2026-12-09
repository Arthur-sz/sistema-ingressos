# Models = as tabelas do banco. Cada classe vira uma tabela no PostgreSQL e
# cada atributo vira uma coluna. Quem cria as tabelas são as migrations
# (makemigrations gera o arquivo, migrate aplica no banco).
#
# Relação entre as tabelas:
#   Evento 1 --- N Compra          (um evento tem várias compras)
#   Compra 1 --- 1 Pagamento       (cada compra tem um pagamento só)
#   Compra 1 --- N Ingresso        (um ingresso por unidade comprada)
#   Compra 1 --- 1 Notificacao     (uma confirmação por compra)

# uuid: pra gerar identificadores aleatórios e únicos (id da compra, código do ingresso)
import uuid
from django.db import models
# F: referencia o valor de OUTRA coluna da mesma linha dentro de uma consulta.
# Q: monta condições (filtros) que dá pra combinar com & | ~ (e, ou, não).
from django.db.models import F, Q


class Evento(models.Model):
    # TextChoices: enum do Django. Cada opção tem (valor salvo no banco, texto
    # pra exibir). Isso limita o campo status só a esses valores.
    class Status(models.TextChoices):
        ATIVO = "ATIVO", "Ativo"
        INATIVO = "INATIVO", "Inativo"

    # Como não declarei id, o Django cria um id automático (BigAutoField, inteiro).
    # CharField = texto curto (precisa de max_length); TextField = texto longo.
    nome = models.CharField(max_length=200)
    descricao = models.TextField()
    local = models.CharField(max_length=200)
    data_hora = models.DateTimeField()
    # DecimalField pra dinheiro, e não float, porque float tem erro de
    # arredondamento (0.1 + 0.2 != 0.3). max_digits=10 com 2 casas decimais.
    valor_unitario = models.DecimalField(max_digits=10, decimal_places=2)
    # PositiveIntegerField cria uma restrição no banco (CHECK >= 0).
    # Então mesmo se algum bug tentasse deixar a disponibilidade negativa,
    # o próprio PostgreSQL recusaria.
    quantidade_total = models.PositiveIntegerField()
    # Quantos ainda podem ser vendidos. Diminui na compra (reserva) e aumenta
    # de volta se o pagamento for recusado ou der erro.
    quantidade_disponivel = models.PositiveIntegerField()
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.ATIVO
    )

    # Meta: configurações extras da tabela
    class Meta:
        constraints = [
            # Restrição no banco: disponível <= total, sempre.
            # F("quantidade_total") compara com a outra coluna da mesma linha.
            models.CheckConstraint(
                condition=Q(quantidade_disponivel__lte=F("quantidade_total")),
                name="evento_disponivel_lte_total",
            ),
        ]

    # __str__ define como o objeto aparece como texto (no admin, no shell, em print)
    def __str__(self):
        return self.nome

class Compra(models.Model):
    # Estados possíveis da compra ao longo do fluxo assíncrono (máquina de estados):
    # AGUARDANDO_PAGAMENTO -> PROCESSANDO_PAGAMENTO -> PAGAMENTO_APROVADO
    #   -> EMITINDO_INGRESSOS -> AGUARDANDO_NOTIFICACAO -> CONCLUIDO
    # Saídas alternativas: PAGAMENTO_RECUSADO (pagamento negado) ou ERRO
    # (esgotou as tentativas). CONCLUIDO, RECUSADO e ERRO são os estados finais.
    class Status(models.TextChoices):
        AGUARDANDO_PAGAMENTO = "AGUARDANDO_PAGAMENTO", "Aguardando pagamento"
        PROCESSANDO_PAGAMENTO = "PROCESSANDO_PAGAMENTO", "Processando pagamento"
        PAGAMENTO_APROVADO = "PAGAMENTO_APROVADO", "Pagamento aprovado"
        PAGAMENTO_RECUSADO = "PAGAMENTO_RECUSADO", "Pagamento recusado"
        EMITINDO_INGRESSOS = "EMITINDO_INGRESSOS", "Emitindo ingressos"
        AGUARDANDO_NOTIFICACAO = "AGUARDANDO_NOTIFICACAO", "Aguardando notificação"
        CONCLUIDO = "CONCLUIDO", "Concluído"
        ERRO = "ERRO", "Erro"

    # Aqui eu troquei o id inteiro por UUID. Motivo: o link de acompanhamento
    # (/compras/<id>/) não exige login, então com id sequencial qualquer um
    # chutava /compras/1/, /compras/2/... e via a compra dos outros.
    # default=uuid.uuid4 -> passo a FUNÇÃO (sem parênteses), pra gerar um novo
    # a cada compra. editable=False -> não aparece em formulário.
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # ForeignKey = chave estrangeira (N compras pra 1 evento).
    # on_delete=PROTECT: o banco NÃO deixa apagar um evento que tem compras
    # (pra não perder histórico). Por isso existe o "inativar" na view.
    # related_name="compras": permite fazer evento.compras.all()
    evento = models.ForeignKey(
        Evento, on_delete=models.PROTECT, related_name="compras"
    )
    nome_cliente = models.CharField(max_length=200)
    # EmailField é um CharField que valida formato de e-mail
    email_cliente = models.EmailField()
    quantidade = models.PositiveIntegerField()
    # valor_total = valor_unitario * quantidade, calculado no services.py.
    # Guardo o valor porque se o preço do evento mudar depois, a compra antiga
    # continua com o valor que foi pago.
    valor_total = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(
        max_length=30,
        choices=Status.choices,
        default=Status.AGUARDANDO_PAGAMENTO,
    )
    # Flag pra devolver os ingressos ao evento UMA vez só. Sem isso, se a
    # mensagem fosse reprocessada, eu devolvia a reserva duas vezes e o evento
    # ficava com mais ingressos do que devia.
    reserva_devolvida = models.BooleanField(default=False)
    # Motivo da falha quando a compra vai pra ERRO. blank=True = pode ficar vazio.
    erro = models.TextField(blank=True)
    # auto_now_add: preenche só na criação. auto_now: atualiza em todo save().
    criada_em = models.DateTimeField(auto_now_add=True)
    atualizada_em = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            # Garantia no banco de que ninguém compra 0 ingressos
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

    # OneToOneField = ForeignKey com UNIQUE: no máximo 1 pagamento por compra.
    # Isso é parte da idempotência: mesmo se a mensagem chegar duas vezes,
    # o banco não deixa criar um segundo pagamento pra mesma compra.
    # related_name="pagamento": acesso com compra.pagamento
    compra = models.OneToOneField(
        Compra, on_delete=models.PROTECT, related_name="pagamento"
    )
    status = models.CharField(
        max_length=15, choices=Status.choices, default=Status.PROCESSANDO
    )
    # null=True: pode ser NULL no banco (ainda não processado)
    # blank=True: pode ficar vazio em formulários (admin)
    processado_em = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        # compra_id: o Django cria esse atributo sozinho pra toda FK; é o valor
        # da coluna, sem precisar buscar a compra no banco.
        return f"Pagamento {self.status} da compra {self.compra_id}"


class Ingresso(models.Model):
    class Status(models.TextChoices):
        EMITIDO = "EMITIDO", "Emitido"
        CANCELADO = "CANCELADO", "Cancelado"

    # Código único do ingresso (seria o que vai no QR code, por exemplo).
    # unique=True cria índice único no banco.
    codigo = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    # N ingressos pra 1 compra -> compra.ingressos.all()
    compra = models.ForeignKey(
        Compra, on_delete=models.PROTECT, related_name="ingressos"
    )
    # Guardo o evento aqui também pra consultar ingressos por evento direto
    evento = models.ForeignKey(
        Evento, on_delete=models.PROTECT, related_name="ingressos"
    )
    nome_cliente = models.CharField(max_length=200)
    # Número do ingresso dentro da compra: 1, 2, 3... até a quantidade
    numero = models.PositiveIntegerField()
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.EMITIDO
    )
    emitido_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            # O par (compra, numero) não se repete. É isso que impede emitir
            # ingresso duplicado se a tarefa de emissão rodar duas vezes:
            # o "ingresso 1 da compra X" só pode existir uma vez.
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

    # 1 notificação por compra (OneToOne), mesma ideia do Pagamento:
    # reprocessar a mensagem não gera e-mail duplicado.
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