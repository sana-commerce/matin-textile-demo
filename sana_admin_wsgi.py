"""Gunicorn/WSGI entry point for the standalone SANA admin host."""
from sana_core.instance_startup import run_configured_instance_bootstrap

# Optional one-time registration is explicitly enabled by a deployment
# manifest. Without that environment variable this has no database side effect.
run_configured_instance_bootstrap()

from sana_core.management_wsgi import create_management_wsgi_app

application = create_management_wsgi_app()
