"""ASGI entrypoint: `uvicorn onecity_api.main:app`."""

import os

from onecity_core.logging_setup import configure_logging

from onecity_api.app import create_app

configure_logging(os.environ.get("LOG_LEVEL", "INFO"))
app = create_app()
