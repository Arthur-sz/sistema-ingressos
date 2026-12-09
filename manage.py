#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""
# Script de linha de comando do Django (gerado pelo startproject).
# É por ele que eu rodo: migrate, runserver, createsuperuser, test e o meu
# comando próprio simular_demanda.
import os
import sys


def main():
    """Run administrative tasks."""
    # Diz pro Django qual arquivo de configurações usar
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        # Se o Django não estiver instalado (ou o venv não estiver ativo)
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc
    # sys.argv são os argumentos digitados, ex.: ["manage.py", "migrate"]
    execute_from_command_line(sys.argv)


# Só roda o main() se o arquivo foi executado direto (e não importado)
if __name__ == '__main__':
    main()
