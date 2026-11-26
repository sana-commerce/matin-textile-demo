"""Gunicorn/WSGI entry point for the standalone SANA admin host."""
from sana_core.management_wsgi import create_management_wsgi_app

application = create_management_wsgi_app()
