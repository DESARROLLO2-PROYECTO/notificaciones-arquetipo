"""Aísla las pruebas de las credenciales externas del .env local."""

import os

os.environ["AMQP_URL"] = ""
os.environ["BREVO_API_KEY"] = ""
