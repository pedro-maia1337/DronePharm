# =============================================================================
# tests/conftest.py
# Ambiente dos testes. As variáveis são definidas antes de qualquer import do
# projeto e têm precedência sobre o .env, que pode conter credenciais reais.
# =============================================================================
import os
import sys

import pytest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RAIZ not in sys.path:
    sys.path.insert(0, RAIZ)

os.environ.update(
    DATABASE_URL="",
    AZURE_PG_HOST=os.getenv("TESTE_PG_HOST", "127.0.0.1"),
    AZURE_PG_PORT=os.getenv("TESTE_PG_PORT", "5434"),
    AZURE_PG_USER="test",
    AZURE_PG_PASSWORD="test",
    AZURE_PG_DATABASE=os.getenv("TESTE_PG_DATABASE", "dronepharm_test"),
    AZURE_PG_SSL="disable",
    OPENWEATHER_API_KEY="",
    CORS_MODE="development",
    REST_AUTH_ENABLED="false",
    REST_WRITE_TOKEN="",
    REST_ADMIN_TOKEN="",
    REST_INGEST_TOKEN="",
    RATE_LIMIT_ENABLED="false",
    WS_INFO_REQUIRE_AUTH="false",
    ORQUESTRACAO_APOS_PEDIDO="false",
    SIMULACAO_VOO_HABILITADA="false",
    SIMULACAO_TEMPO_MULTIPLICADOR="1",
    SIMULACAO_INTERVALO_S="2",
)


@pytest.fixture(autouse=True)
def _restaurar_app_state():
    """Um teste que liga autenticação ou rate limit não afeta os seguintes."""
    yield
    app = getattr(sys.modules.get("server.app"), "app", None)
    if app is not None:
        for nome in ("rest_auth_enabled", "rate_limit_enabled"):
            if hasattr(app.state, nome):
                delattr(app.state, nome)
