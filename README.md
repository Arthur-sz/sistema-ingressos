# Sistema de Venda de Ingressos

Plataforma de venda de ingressos com processamento assíncrono usando **Django**, **RabbitMQ**, **Celery** e **PostgreSQL**. O cliente faz a compra e recebe a resposta na hora. Pagamento, emissão dos ingressos e notificação rodam em segundo plano, cada etapa na sua fila e com workers próprios.

**Identificador do projeto:** `fila_orbita_7294`

## Arquitetura

```mermaid
flowchart LR
    C[Cliente / Navegador] -- HTTP --> W[Django<br/>web]
    W -- lê/grava --> DB[(PostgreSQL)]
    W -- publica --> P[[fila pagamentos]]
    P --> WP[worker_pagamentos]
    WP -- publica se aprovado --> I[[fila ingressos]]
    I --> WI[worker_ingressos]
    WI -- publica --> N[[fila notificacoes]]
    N --> WN[worker_notificacoes]
    WP & WI & WN -- lê/grava --> DB
    subgraph RabbitMQ
      P
      I
      N
    end
```

- **web (Django):** cadastro de eventos, loja, compra, acompanhamento da compra e dashboard. Só registra a compra e publica a primeira tarefa.
- **RabbitMQ:** broker das mensagens. A interface de gerenciamento fica em <http://localhost:15672>.
- **Workers Celery:** um serviço por fila. Cada um pode ser iniciado, parado e replicado sem reiniciar o Django.
- **PostgreSQL:** guarda eventos, compras, pagamentos, ingressos e notificações.

### Filas

| Fila | Tarefa | Responsabilidade | Tempo simulado |
|------|--------|------------------|----------------|
| `pagamentos` | `processar_pagamento` | Aprova ou recusa o pagamento. Se recusar, devolve a reserva | 5–10 s |
| `ingressos` | `emitir_ingressos` | Emite um ingresso (com código único) por unidade comprada | 3–5 s |
| `notificacoes` | `enviar_notificacao` | Registra e "envia" a confirmação (no log do worker) e conclui a compra | — |

### Fluxo de mensageria

```mermaid
sequenceDiagram
    participant Cliente
    participant Django
    participant pagamentos
    participant ingressos
    participant notificacoes
    Cliente->>Django: POST compra
    Django->>Django: trava o evento, reserva e registra (AGUARDANDO_PAGAMENTO)
    Django->>pagamentos: processar_pagamento (após o commit)
    Django-->>Cliente: redireciona para o acompanhamento (sem esperar)
    pagamentos->>pagamentos: PROCESSANDO_PAGAMENTO
    alt aprovado
        pagamentos->>ingressos: emitir_ingressos (PAGAMENTO_APROVADO)
        ingressos->>ingressos: EMITINDO_INGRESSOS
        ingressos->>notificacoes: enviar_notificacao (AGUARDANDO_NOTIFICACAO)
        notificacoes->>notificacoes: CONCLUIDO
    else recusado
        pagamentos->>pagamentos: devolve a reserva (PAGAMENTO_RECUSADO)
    end
```

Cada tarefa só publica a próxima depois que a sua transação é gravada (`transaction.on_commit`). Assim, uma etapa nunca começa antes da anterior terminar com sucesso.

Se uma tarefa esgotar as novas tentativas, a compra vai para `ERRO`. Quando o pagamento ainda não tinha sido aprovado, a reserva também é devolvida.

### Concorrência e idempotência

| Garantia | Como |
|----------|------|
| Não vender além do disponível | `select_for_update` no evento ao reservar |
| Disponível nunca negativo | `PositiveIntegerField` (restrição no banco) |
| Ingresso não duplicado | restrição única `(compra, numero)` + `get_or_create` |
| Pagamento processado uma vez só | `Pagamento` 1:1 com a compra; o resultado só é gravado se ainda estiver `PROCESSANDO` |
| Reserva devolvida uma vez só | campo `reserva_devolvida` |
| Mensagem reentregue | cada tarefa confere o status da compra e retoma ou ignora |

### Tratamento de falhas

- **ACK tardio** (`CELERY_TASK_ACKS_LATE`): a mensagem só é confirmada quando a tarefa termina. Se o worker morrer, o RabbitMQ devolve a mensagem para a fila (`CELERY_TASK_REJECT_ON_WORKER_LOST`).
- **Prefetch 1:** cada worker reserva uma mensagem por vez.
- **Novas tentativas:** até 3, com intervalo de `TAREFA_INTERVALO_TENTATIVA` segundos (5 por padrão), para `FalhaTemporaria` e erros de conexão com o banco.
- **Registro de erros:** as falhas aparecem no log do worker, e a falha final fica gravada no campo `erro` da compra.
- **Falha controlada:** `SIMULAR_FALHA_TAXA` (de 0 a 1) define a probabilidade de cada tarefa falhar de propósito.

## Como executar (Docker)

```bash
cp .env.example .env          # ajuste as senhas se quiser
docker compose up -d --build
docker compose exec web python manage.py createsuperuser
```

| Endereço | O que é |
|----------|---------|
| <http://localhost:8000/> | Loja (eventos disponíveis) |
| <http://localhost:8000/gerenciar/dashboard/> | Dashboard e simulação de demanda (exige login) |
| <http://localhost:8000/gerenciar/eventos/> | Cadastro de eventos |
| <http://localhost:15672/> | RabbitMQ Management (usuário e senha do `.env`) |

Variáveis úteis no `.env`:

| Variável | Padrão | Uso |
|----------|--------|-----|
| `PAGAMENTO_TAXA_APROVACAO` | `0.8` | Chance de o pagamento ser aprovado |
| `PAGAMENTO_RESULTADO_FORCADO` | vazio | `APROVADO` ou `RECUSADO` força o resultado |
| `SIMULAR_FALHA_TAXA` | `0` | Chance de cada tarefa falhar (demonstração de novas tentativas) |
| `WORKER_CONCORRENCIA` | `1` | Processos por worker |

Depois de alterar o `.env`, recrie os workers com `docker compose up -d`.

### Sem Docker (desenvolvimento)

```bash
python -m venv .venv && .venv/Scripts/activate   # Linux/Mac: source .venv/bin/activate
pip install -r requirements.txt
docker compose up -d postgres rabbitmq
python manage.py migrate
python manage.py runserver
# em outros terminais (no Windows, use --pool=solo)
celery -A config worker -Q pagamentos -n pagamentos@%h --pool=solo -l info
celery -A config worker -Q ingressos -n ingressos@%h --pool=solo -l info
celery -A config worker -Q notificacoes -n notificacoes@%h --pool=solo -l info
```

## Testes automatizados

```bash
docker compose exec web python manage.py test
```

Os testes cobrem: pagamento aprovado e recusado, disponibilidade respeitada (inclusive com 100 compras simultâneas no PostgreSQL), reprocessamento sem duplicatas, reentrega após queda do worker, novas tentativas, status `ERRO` após esgotar as tentativas e resposta HTTP sem esperar o processamento.

**Resultado (09/12/2026, no contêiner `web`):** 10 testes, todos OK (0,39 s).

## Roteiro dos testes obrigatórios (apresentação)

| Teste | Como demonstrar | Resultado esperado |
|-------|-----------------|--------------------|
| Pagamento aprovado | `PAGAMENTO_RESULTADO_FORCADO=APROVADO`, comprar e abrir o acompanhamento | Compra `CONCLUIDO` e ingressos na página |
| Pagamento recusado | `PAGAMENTO_RESULTADO_FORCADO=RECUSADO` e comprar | `PAGAMENTO_RECUSADO` e disponibilidade de volta no evento |
| Worker desligado | `docker compose stop worker_pagamentos` e simular 10 compras | Mensagens acumulam na fila `pagamentos` (RabbitMQ Management) |
| Worker reiniciado | `docker compose start worker_pagamentos` | As pendentes são consumidas |
| Interrupção abrupta | Durante um pagamento (5–10 s), `docker compose kill worker_pagamentos` e depois `start` | A mensagem não confirmada volta para a fila e a compra termina normalmente |
| Múltiplos consumidores | `docker compose up -d --scale worker_pagamentos=3` | 3 consumidores na fila e as tarefas divididas entre eles (logs: `docker compose logs -f worker_pagamentos`) |
| Pico de demanda | Dashboard → 100 solicitações | A fila cresce e depois é esvaziada |
| Falha temporária | `SIMULAR_FALHA_TAXA=0.5` e comprar | Logs com "nova tentativa em 5s" e compra concluída (ou `ERRO` após 3 novas tentativas) |
| Compras simultâneas | Evento com 30 ingressos → 50 solicitações | Só 30 registradas e disponível = 0 |
| Reprocessamento | Teste `test_reprocessamento_nao_duplica_registros` / interrupção abrupta | Sem pagamentos, ingressos ou notificações duplicados |
| Comunicação assíncrona | Comprar e ver o redirecionamento imediato | A página abre em `AGUARDANDO_PAGAMENTO` e se atualiza sozinha |

### Resultados observados (execução de 09/12/2026)

Ambiente: Docker Compose no macOS (Apple Silicon), Django 6.1.4, Celery 5.7.0, PostgreSQL 18 e RabbitMQ 4.4.1.

| Teste | O que foi observado |
|-------|---------------------|
| Pagamento aprovado | Compra de 2 ingressos terminou em `CONCLUIDO`, com 2 ingressos de códigos únicos. Pagamento 9,66 s, emissão 4,77 s e notificação 0,06 s |
| Pagamento recusado | Compra de 3 em `PAGAMENTO_RECUSADO` (8,57 s), `reserva_devolvida=True`, 0 ingressos e o disponível do evento voltou ao valor anterior (198 de 200) |
| Worker desligado | Com `worker_pagamentos` parado e 10 solicitações, a fila `pagamentos` ficou com 10 mensagens prontas e 0 consumidores. As outras filas seguiram com 1 consumidor |
| Worker reiniciado | Ao religar, a fila foi de 10 a 0 e as 10 compras terminaram (8 concluídas e 2 recusadas, com o estoque das recusadas devolvido: 188 para 190) |
| Interrupção abrupta | `docker compose kill` durante o pagamento: a tarefa `73fd6c5b` foi recebida e não terminou. Depois do `start`, o mesmo ID foi recebido de novo e concluído em 5,3 s. Ficaram 1 pagamento, 1 ingresso e 1 notificação, sem duplicatas |
| Múltiplos consumidores | Com 3 réplicas (3 consumidores na fila), 30 solicitações foram processadas em 77,7 s (0,39 pagamentos/s), divididas em 10, 11 e 9 tarefas por réplica |
| Pico de demanda | 100 solicitações registradas em 0,26 s. A fila `pagamentos` foi a 97 mensagens prontas + 3 em processamento e esvaziou. A fila `ingressos` chegou a 13 mensagens |
| Falha temporária | Com `SIMULAR_FALHA_TAXA=0.5`, a mesma compra falhou nas três etapas: 1 nova tentativa no pagamento, 2 na emissão e 3 na notificação (o limite), com 5 s entre elas, e terminou em `CONCLUIDO` |
| Compras simultâneas | Evento de 30 ingressos e 50 solicitações: 30 registradas, 20 recusadas por falta de disponibilidade, disponível 0 de 30 e 30 compras no banco |
| Reprocessamento | `test_reprocessamento_nao_duplica_registros` OK e suíte de 10 testes OK; a reentrega real do teste de interrupção também não duplicou registros |
| Comunicação assíncrona | A página da compra abriu em 207 ms em "Aguardando pagamento" e se atualizou sozinha (consulta a `/status/` a cada 2 s) até `CONCLUIDO`, em cerca de 12 s |

## Testes de escalabilidade

Mesmas condições em todos os cenários: 50 solicitações de 1 ingresso, evento com estoque suficiente para as três rodadas, `WORKER_CONCORRENCIA=1` e pagamento de 5 a 10 s.

```bash
docker compose up -d --scale worker_pagamentos=1     # depois 2 e 3
docker compose exec web python manage.py simular_demanda 50 --evento <ID>
```

O comando dispara as compras simultâneas e espera os workers consumirem todos os pagamentos. No fim, mostra o tempo total, a vazão (pagamentos/s) e o tempo médio e máximo entre a compra e o pagamento. Acompanhe o acúmulo na fila `pagamentos` pelo RabbitMQ Management.

### Resultados medidos (09/12/2026)

Mesma sequência nas três rodadas: 50 solicitações no evento 8, `WORKER_CONCORRENCIA=1`, pagamento de 5 a 10 s, filas zeradas antes de cada rodada.

| Solicitações | Workers de pagamento | Registro | Tempo até processar os pagamentos | Pagamentos/s | Espera média | Espera máxima |
|-------------:|---------------------:|---------:|----------------------------------:|-------------:|-------------:|--------------:|
| 50 | 1 | 0,18 s | 383,5 s | 0,13 | não registrada | não registrada |
| 50 | 2 | 0,17 s | 196,7 s | 0,25 | 102,4 s | 196,0 s |
| 50 | 3 | 0,17 s | 130,2 s | 0,38 | 66,8 s | 129,6 s |

**Ganho em relação a 1 worker:** com 2 workers o tempo caiu para 51% (cerca de 1,95x mais rápido); com 3 workers, para 34% (cerca de 2,95x). O ganho foi quase linear porque o pagamento é simulado com `sleep` (espera, não CPU) e as tarefas são independentes. A conta teórica, 50 pagamentos x 7,5 s / N workers, dá 375 s, 188 s e 125 s, e os valores medidos ficaram próximos.

O registro das compras ficou em torno de 0,17 s nas três rodadas: o cliente recebe a resposta imediatamente, independentemente de quantos workers existam. Só o tempo até concluir o pagamento diminui. Na rodada com 1 worker o comando não exibiu a espera média e máxima, e esses valores não foram estimados.

**Rodada anterior (30 solicitações, 3 workers):** registro em 0,13 s, 77,7 s até processar os pagamentos, 0,39 pagamentos/s, espera média de 39,5 s e máxima de 76,7 s (`simular_demanda 30 --evento 6`).

**Pico de demanda (100 solicitações, 3 workers de pagamento):** as 100 compras foram registradas em 0,26 s, a fila `pagamentos` chegou a 97 mensagens prontas e o fluxo completo (pagamento, emissão e notificação) levou cerca de 5 min 40 s.

**Gargalo observado:** durante essa rodada a fila `ingressos` chegou a 13 mensagens enquanto `pagamentos` ainda tinha 18. Com 3 workers de pagamento e apenas 1 de emissão, a emissão passou a limitar o fluxo. Cada fila escala de forma independente (`docker compose up -d --scale worker_ingressos=2`).

## Limitações conhecidas

- Se a emissão ou a notificação falhar depois de o pagamento ter sido aprovado, a compra vai para `ERRO` e a reserva continua retida: não há estorno nem compensação.
- Se o RabbitMQ estiver fora do ar logo depois do commit, a compra fica registrada sem a tarefa de pagamento (não há reenvio automático).
- Configuração de desenvolvimento: `DEBUG=True`, `SECRET_KEY` no código e `runserver` no contêiner web. Os workers rodam como `root` dentro do contêiner (o Celery avisa no log).
- O dashboard atualiza os totais e a lista sozinho, mas o menu de eventos da simulação só se atualiza ao recarregar a página.
