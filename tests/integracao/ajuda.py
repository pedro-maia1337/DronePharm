"""Passos comuns aos testes de integração."""
import asyncio


async def calcular(api, ids=None, **extra):
    r = await api.post("/rotas/calcular", json={"drone_id": "DP-01", "pedido_ids": ids, "vento_ms": 0, **extra})
    assert r.status_code == 200, r.text
    return r.json()


async def esperar(condicao, limite_s=15):
    fim = asyncio.get_running_loop().time() + limite_s
    while asyncio.get_running_loop().time() < fim:
        if await condicao():
            return
        await asyncio.sleep(0.03)
    raise AssertionError("tempo esgotado")


async def status_pedidos(sql):
    return {r["id"]: r["status"] for r in await sql("SELECT id, status FROM pedidos ORDER BY id")}
