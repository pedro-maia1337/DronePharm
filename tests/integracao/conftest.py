# =============================================================================
# tests/integracao/conftest.py
# API completa sobre um PostgreSQL real e descartável
#
# Só roda com TESTE_PG_HOST definido, porque APAGA todas as tabelas do banco
# `dronepharm_test` a cada teste. Para rodar arquivos em paralelo, dê a cada
# processo um banco próprio em TESTE_PG_DATABASE (o nome começa com dronepharm_test).
# =============================================================================
import os

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool


def pytest_collection_modifyitems(items):
    pular = pytest.mark.skip(reason="defina TESTE_PG_HOST para rodar com PostgreSQL")
    for item in items:
        if "integracao" in str(item.path):
            item.add_marker(pytest.mark.integracao)
            if not os.getenv("TESTE_PG_HOST"):
                item.add_marker(pular)


@pytest_asyncio.fixture
async def banco(monkeypatch):
    """Esquema recriado do zero; cada conexão pertence ao event loop do teste."""
    from bd import database
    from bd.models import Base

    engine = create_async_engine(
        database.engine.url,
        poolclass=NullPool,
        connect_args={"server_settings": {"timezone": "UTC"}},
    )
    assert engine.url.database.startswith("dronepharm_test")
    monkeypatch.setattr(database, "engine", engine)
    original = database.AsyncSessionLocal.kw["bind"]
    database.AsyncSessionLocal.configure(bind=engine)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await database.init_db()
    yield database.AsyncSessionLocal

    from server.services.simulacao_voo import encerrar_simulacoes
    await encerrar_simulacoes()
    database.AsyncSessionLocal.configure(bind=original)
    await engine.dispose()


@pytest_asyncio.fixture
async def api(banco):
    from server.app import app
    transporte = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transporte, base_url="http://teste/api/v1") as c:
        yield c


@pytest.fixture
def sql(banco):
    """Consulta direta, para conferir o que ficou gravado."""
    async def executar(consulta, **parametros):
        async with banco() as db:
            resultado = await db.execute(text(consulta), parametros)
            linhas = [dict(r) for r in resultado.mappings()] if resultado.returns_rows else []
            await db.commit()
            return linhas
    return executar


@pytest.fixture
def simulacao_rapida(monkeypatch):
    """Liga a simulação a 400x: uma missão de 10 min leva 1,5 s."""
    from server.services import simulacao_voo
    monkeypatch.setattr(simulacao_voo, "SIMULACAO_VOO_HABILITADA", True)
    monkeypatch.setattr(simulacao_voo, "SIMULACAO_TEMPO_MULTIPLICADOR", 400.0)
    monkeypatch.setattr(simulacao_voo, "SIMULACAO_INTERVALO_S", 0.02)


@pytest_asyncio.fixture
async def cenario(api):
    """Um depósito, um drone e três pedidos próximos."""
    async def criar(caminho, **corpo):
        r = await api.post(caminho, json=corpo)
        assert r.status_code == 201, r.text
        return r.json()

    deposito = await criar(
        "/farmacias/", nome="Depósito Teste", cnpj="12345678000195",
        latitude=-19.9167, longitude=-43.9345, deposito=True,
    )
    drone = await criar("/drones/", id="DP-01", nome="Drone 1")

    async def pedido(latitude, longitude, peso_kg=0.4, prioridade=2):
        return await criar(
            "/pedidos/", coordenada={"latitude": latitude, "longitude": longitude},
            peso_kg=peso_kg, prioridade=prioridade, descricao="Teste",
            farmacia_id=deposito["id"],
        )

    pedidos = [
        await pedido(-19.9200, -43.9380),
        await pedido(-19.9230, -43.9400),
        await pedido(-19.9250, -43.9360),
    ]
    return {
        "deposito": deposito, "drone": drone, "novo_pedido": pedido,
        "ids": [p["id"] for p in pedidos],
    }
