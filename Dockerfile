# Receita da imagem Docker da minha aplicação. A MESMA imagem é usada pelo
# serviço web (Django) e pelos 3 workers Celery; o que muda é o comando
# que cada um roda (definido no docker-compose.yml).

# Imagem base: Python 3.13 na versão "slim" (Debian enxuto, imagem menor)
FROM python:3.13-slim

# PYTHONDONTWRITEBYTECODE=1: não cria os arquivos .pyc (cache) dentro do container
# PYTHONUNBUFFERED=1: o print/log sai na hora, sem buffer -> aparece no "docker compose logs"
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Pasta de trabalho dentro do container (os próximos comandos rodam nela)
WORKDIR /app
# Copio primeiro só o requirements.txt e instalo as dependências. Motivo:
# cache de camadas do Docker. Se eu só mudar código, essa camada do pip
# é reaproveitada e o build fica muito mais rápido.
COPY requirements.txt .
# --no-cache-dir: não guarda o cache do pip, deixa a imagem menor
RUN pip install --no-cache-dir -r requirements.txt
# Agora sim copio o resto do projeto (o .dockerignore tira o que não precisa)
COPY . .

# Documenta que o container usa a porta 8000 (quem publica é o compose)
EXPOSE 8000
# Comando padrão (usado pelo serviço web): aplica as migrations e sobe o
# servidor. 0.0.0.0 pra aceitar conexão de fora do container (com
# 127.0.0.1 só o próprio container acessaria).
# Os workers sobrescrevem isso com o "command:" do compose.
CMD ["sh", "-c", "python manage.py migrate && python manage.py runserver 0.0.0.0:8000"]
