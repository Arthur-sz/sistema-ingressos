# Sistema de Venda de Ingressos

Trabalho acadêmico (UGB, 4º semestre). Sistema web de venda de ingressos com processamento assíncrono: a compra é registrada pela aplicação web e processada em etapas por workers independentes, ligados por filas.

**Stack:** Django, RabbitMQ, Celery, PostgreSQL, HTML/CSS/JS, Docker / Docker Compose.

**Identificador de verificação da mensageria:** `fila_orbita_7294`
(constante `CHECKPOINT_MENSAGERIA` em `config/settings.py`; comentários em `config/celery.py` e `vendas/tasks.py`).

> **Status: versão parcial, em desenvolvimento.** Este README descreve apenas o que já existe e o que foi realmente observado nos testes. Os itens pendentes estão listados abaixo e o README será completado com os resultados finais.

## Fluxo

```
Compra (web) ──► fila pagamentos ──► fila ingressos ──► fila notificacoes
                  processar_pagamento   emitir_ingressos   enviar_notificacao (pendente)
```

Status da compra:

```
AGUARDANDO_PAGAMENTO → PROCESSANDO_PAGAMENTO → PAGAMENTO_APROVADO → EMITINDO_INGRESSOS
→ AGUARDANDO_NOTIFICACAO → CONCLUIDO
                         ↘ PAGAMENTO_RECUSADO (estoque devolvido, reserva_devolvida=True)
ERRO (reservado para o tratamento de falhas, ainda não utilizado)
```

- **Compra:** valida evento ativo e estoque, desconta o estoque e cria a compra numa transação (`transaction.atomic` + `select_for_update`). A tarefa de pagamento só é publicada depois do commit (`transaction.on_commit`).
- **Pagamento:** simulado, 5 a 10 s, aprovado ou recusado; resultado gravado em `Pagamento`. Recusa devolve o estoque na mesma transação. Aprovação publica a emissão.
- **Emissão:** simulada, 3 a 5 s; cria um `Ingresso` por unidade comprada (código único, compra, evento, nome do cliente, data de emissão, status). A compra termina em `AGUARDANDO_NOTIFICACAO`.
- **Notificação:** ainda não implementada (existe só uma tarefa de teste e o model `Notificacao`).

Filas e roteamento (exchange `celery`, tipo direct, uma `routing_key` por fila):

| Fila | Tarefa |
|---|---|
| `pagamentos` | `vendas.tasks.processar_pagamento` |
| `ingressos` | `vendas.tasks.emitir_ingressos` |
| `notificacoes` | `vendas.tasks.enviar_notificacao` |

## Versões usadas

Python 3.15.2, Django 6.1.4, psycopg 3.3.9 (binary), Celery 5.7.0, PostgreSQL 18, RabbitMQ 4.4.1 (imagem `management`). Dependências Python em `requirements.txt`.

## Como rodar

Pré-requisitos: Python 3, Docker Desktop em execução.

```bash
git clone <url-do-repositorio>
cd sistema-ingressos
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # edite usuário e senhas
docker compose up -d        # PostgreSQL e RabbitMQ
python manage.py migrate
python manage.py createsuperuser
```

Quatro terminais, todos com a venv ativa e na raiz do projeto:

```bash
# 1) aplicação web
python manage.py runserver

# 2, 3 e 4) um worker por fila (nome de nó único, concorrência 1)
celery -A config worker -Q pagamentos   -n pagamentos@%h   -c 1 -l info
celery -A config worker -Q ingressos    -n ingressos@%h    -c 1 -l info
celery -A config worker -Q notificacoes -n notificacoes@%h -c 1 -l info
```

Atenção:
- Dois workers com o mesmo `-n` causam `ResourceLocked(405)` no RabbitMQ.
- Para parar um worker, use `Ctrl + C` **uma vez** e espere o prompt voltar.
- Não use `docker compose down -v` (apaga os volumes com os dados).
- Depois de alterar `vendas/tasks.py` ou `config/settings.py`, reinicie os workers afetados.

Endereços:

| URL | Descrição |
|---|---|
| `/` | Eventos disponíveis (público) |
| `/eventos/<id>/comprar/` | Compra (público) |
| `/compras/<uuid>/` | Detalhe da compra (público) |
| `/contas/login/` | Login |
| `/gerenciar/eventos/` | Gestão de eventos (exige login) |
| `/admin/` | Admin do Django |
| `http://localhost:15672` | Painel do RabbitMQ (usuário e senha do `.env`) |

## Variáveis de ambiente

`.env` não é versionado; use `.env.example` como modelo.

| Variável | Uso |
|---|---|
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Banco de dados |
| `POSTGRES_HOST`, `POSTGRES_PORT` | Host e porta do banco (`localhost`, `5432`) |
| `RABBITMQ_DEFAULT_USER`, `RABBITMQ_DEFAULT_PASS` | Usuário e senha do RabbitMQ |
| `RABBITMQ_HOST` | Host do broker (padrão `localhost`) |

Parâmetros opcionais da simulação (lidos de variáveis de ambiente por `config/settings.py`):

| Variável | Padrão | Uso |
|---|---|---|
| `PAGAMENTO_ATRASO_MIN` / `PAGAMENTO_ATRASO_MAX` | `5` / `10` | Atraso do pagamento (s) |
| `PAGAMENTO_TAXA_APROVACAO` | `0.8` | Probabilidade de aprovação. **Valor padrão arbitrário; o enunciado não define a taxa.** |
| `PAGAMENTO_RESULTADO_FORCADO` | vazio | `APROVADO` ou `RECUSADO` força o resultado (testes) |
| `EMISSAO_ATRASO_MIN` / `EMISSAO_ATRASO_MAX` | `3` / `5` | Atraso da emissão (s) |

Exemplo (worker de pagamentos com recusa forçada e atraso curto, só para desenvolvimento):

```bash
PAGAMENTO_ATRASO_MIN=1 PAGAMENTO_ATRASO_MAX=2 PAGAMENTO_RESULTADO_FORCADO=RECUSADO \
celery -A config worker -Q pagamentos -n pagamentos@%h -c 1 -l info
```

## Verificações úteis

```bash
# filas, mensagens e consumers
docker compose exec rabbitmq rabbitmqctl list_queues name messages_ready messages_unacknowledged consumers

# workers em execução (esperado: pagamentos, ingressos, notificacoes)
ps -eo pid,tty,command | grep "[c]elery -A config worker" | grep -o "\-Q [a-z]*"

# compra sem navegador (precisa de um evento ativo com estoque)
python manage.py shell -c "from vendas.models import Evento; from vendas.services import registrar_compra; e = Evento.objects.filter(status=Evento.Status.ATIVO, quantidade_disponivel__gte=1).first(); registrar_compra(e.pk, 'Teste', 'teste@exemplo.com', 1)"
```

## Resultados observados nos testes

Ambiente: macOS (Apple Silicon), Python 3.15.2, 1 worker por fila com `-c 1`. Testes feitos em 07 e 08/12/2026. Todos são amostras pequenas de desenvolvimento, não medições de desempenho.

| Teste | Resultado observado |
|---|---|
| Roteamento por fila | Cada tarefa executou apenas no worker da própria fila (logs dos três workers). |
| Worker desligado e reiniciado | Com o worker parado, a mensagem ficou guardada na fila; ao reiniciar, foi processada (verificado em `pagamentos` e `ingressos`). |
| Compra inválida (evento inativo, estoque insuficiente) | Nenhuma tarefa publicada. |
| Pagamento, atraso padrão, 3 compras simultâneas | 8,98 s, 9,35 s e 6,88 s, processadas uma após a outra; cerca de 25 s no total. |
| Pagamento aprovado | Compra em `PAGAMENTO_APROVADO`; estoque descontado uma vez; `Pagamento` aprovado com `processado_em`. |
| Pagamento recusado (compra de 2) | `PAGAMENTO_RECUSADO`, `reserva_devolvida=True`; estoque voltou de 3 para 3. |
| Conservação de estoque (3 compras de 1: 2 aprovadas, 1 recusada) | Estoque de 3 para 1, como esperado. |
| Emissão (compra de 3) | 3 ingressos numerados de 1 a 3, códigos distintos, status `EMITIDO`; compra em `AGUARDANDO_NOTIFICACAO`. |
| Emissão após recusa | 0 ingressos. |
| Emissão, atraso padrão | 3,23 s (uma amostra, compra de 2). |

## Pendências

- Envio de notificações (e fechamento da compra em `CONCLUIDO`)
- Acompanhamento automático
- Controle de concorrência e idempotência
- Tratamento de falhas e novas tentativas
- Dashboard administrativo
- Simulação de demanda e testes de escalabilidade
- Docker e Docker Compose da aplicação completa (hoje o Compose sobe apenas PostgreSQL e RabbitMQ)
- Testes obrigatórios do enunciado
- Revisão geral e atualização deste README com os resultados finais

## Limitações conhecidas

- Se o RabbitMQ estiver fora do ar no momento da publicação (depois do commit), a compra pode ficar parada sem a tarefa seguinte.
- Se um worker morrer durante o processamento, a compra pode ficar presa em `PROCESSANDO_PAGAMENTO` ou `EMITINDO_INGRESSOS`; com o ACK padrão do Celery a mensagem pode se perder. Tratamento previsto na etapa de falhas.
- A reexecução de tarefas ainda não foi testada (`get_or_create` por `(compra, numero)` e a conferência de status dão proteção parcial).
- Python 3.15.2 não consta, até onde sei, entre as versões oficialmente suportadas pelo Django 6.1; funcionou nos testes até aqui.
- Testado apenas em macOS; Windows não foi testado.

## Estrutura

```
config/            settings.py, celery.py, urls.py
vendas/            models.py, services.py, forms.py, views.py, urls.py, tasks.py, templates/
docker-compose.yml PostgreSQL e RabbitMQ
.env.example       modelo de variáveis de ambiente
requirements.txt
```
