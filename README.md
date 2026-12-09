# Sistema de Venda de Ingressos

Plataforma de venda de ingressos com processamento assíncrono usando **Django**, **RabbitMQ**, **Celery** e **PostgreSQL**. O cliente faz a compra e recebe a resposta na hora. Pagamento, emissão dos ingressos e notificação rodam em segundo plano, cada etapa na sua fila e com workers próprios.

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

## Testes de escalabilidade

Mesmas condições em todos os cenários: 100 solicitações de 1 ingresso, evento com pelo menos 100 disponíveis, `WORKER_CONCORRENCIA=1` e pagamento de 5 a 10 s.

```bash
docker compose up -d --scale worker_pagamentos=1     # depois 2 e 3
docker compose exec web python manage.py simular_demanda 100 --evento <ID>
```

O comando dispara as compras simultâneas e espera os workers consumirem todos os pagamentos. No fim, mostra o tempo total, a vazão (pagamentos/s) e o tempo médio e máximo entre a compra e o pagamento. Acompanhe o acúmulo na fila `pagamentos` pelo RabbitMQ Management.

### Resultados (100 solicitações, concorrência 1 por worker)

| Workers de pagamento | Tempo total (s) | Pagamentos/s | Espera média (s) | Espera máxima (s) | Pico da fila |
|---------------------:|----------------:|-------------:|-----------------:|------------------:|-------------:|
| 1 | 826,5 | 0,12 | 405,0 | 824,7 | 100 |
| 2 | 413,5 | 0,24 | 216,4 | 411,0 | 98 |
| 3 | 256,1 | 0,39 | 131,4 | 254,6 | 97 |

As 100 compras foram registradas em 0,5 a 1,5 s em todos os cenários. A resposta ao cliente não depende da quantidade de workers. O que muda é quanto tempo as mensagens ficam acumuladas na fila.

- **Escala quase linear:** 2 workers levaram 50% do tempo de 1 worker, e 3 workers levaram 31% (o ideal seria 33%). O tempo médio de pagamento (≈ 8 s) fica perto do esperado, 7,5 s.
- **Acúmulo:** o pico da fila é praticamente o mesmo nos três cenários, porque as 100 mensagens chegam em menos de 2 s. A diferença está na velocidade com que a fila esvazia: em média, uma compra esperou 405 s com 1 worker e 131 s com 3.
- **Distribuição:** numa rodada extra de 30 compras com 3 workers, o RabbitMQ dividiu os pagamentos em 9, 10 e 11 por worker (prefetch 1 + ACK tardio).
- **Próximo gargalo:** com 3 workers de pagamento, cerca de 0,31 aprovações/s chegam à fila `ingressos`. O único worker de emissão processa cerca de 0,25/s (4 s por compra), então essa fila tende a acumular. Cada fila escala de forma independente com `--scale`.
