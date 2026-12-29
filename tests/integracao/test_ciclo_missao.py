"""Cálculo, despacho e voo simulado, com banco real."""
import asyncio
from types import SimpleNamespace

import pytest

from tests.integracao.ajuda import calcular, esperar, status_pedidos

pytestmark = pytest.mark.asyncio


# ── Cálculo ──────────────────────────────────────────────────────────────────

async def test_calculo_persiste_rota_e_pedidos(api, cenario, sql):
    corpo = await calcular(api)
    assert corpo["total_voos"] == 1 and corpo["pedidos_nao_atendidos"] == []
    rota = corpo["rotas"][0]
    assert sorted(rota["pedido_ids"]) == cenario["ids"]
    assert len(rota["waypoints"]) == 5
    assert rota["waypoints"][0]["label"] == "Depósito Teste"
    assert rota["criada_em"].endswith(("Z", "+00:00"))
    assert set((await status_pedidos(sql)).values()) == {"calculado"}
    # T = D/v + 30 s por entrega
    assert rota["tempo_min"] == pytest.approx((rota["distancia_km"] * 100 + 90) / 60, abs=0.02)


async def test_pedido_fora_de_alcance_continua_pendente(api, cenario, sql):
    longe = await cenario["novo_pedido"](-20.40, -44.40)
    corpo = await calcular(api)
    assert [n["pedido_id"] for n in corpo["pedidos_nao_atendidos"]] == [longe["id"]]
    assert "km" in corpo["pedidos_nao_atendidos"][0]["motivo"]
    status = await status_pedidos(sql)
    assert status.pop(longe["id"]) == "pendente"
    assert set(status.values()) == {"calculado"}


async def test_somente_pedidos_inalcancaveis_retorna_422(api, cenario):
    longe = await cenario["novo_pedido"](-20.40, -44.40)
    r = await api.post("/rotas/calcular", json={"drone_id": "DP-01", "pedido_ids": [longe["id"]], "vento_ms": 0})
    assert r.status_code == 422


async def test_vento_manual_acima_do_limite_retorna_422(api, cenario):
    r = await api.post("/rotas/calcular", json={"drone_id": "DP-01", "vento_ms": 13})
    assert r.status_code == 422


# ── Despacho ─────────────────────────────────────────────────────────────────

async def test_drone_nao_executa_duas_rotas(api, cenario):
    a, b, c = cenario["ids"]
    r1 = (await calcular(api, [a]))["rotas"][0]["id"]
    r2 = (await calcular(api, [b, c]))["rotas"][0]["id"]
    respostas = await asyncio.gather(
        api.post(f"/rotas/{r1}/despachar"), api.post(f"/rotas/{r2}/despachar")
    )
    assert sorted(r.status_code for r in respostas) == [200, 409]


async def test_despacho_simultaneo_da_mesma_rota(api, cenario):
    rota = (await calcular(api))["rotas"][0]["id"]
    respostas = await asyncio.gather(*(api.post(f"/rotas/{rota}/despachar") for _ in range(3)))
    assert sorted(r.status_code for r in respostas) == [200, 409, 409]


async def test_bateria_insuficiente_impede_despacho(api, cenario, sql):
    rota = (await calcular(api))["rotas"][0]["id"]
    await sql("UPDATE drones SET bateria_pct = 0.05")
    r = await api.post(f"/rotas/{rota}/despachar")
    assert r.status_code == 409 and "Bateria" in r.json()["detail"]


# ── Simulação ────────────────────────────────────────────────────────────────

async def test_missao_simulada_completa(api, cenario, sql, simulacao_rapida):
    rota = (await calcular(api))["rotas"][0]
    r = await api.post(f"/rotas/{rota['id']}/despachar")
    assert r.status_code == 200 and r.json()["simulacao_iniciada"]

    async def concluida():
        # Nunca há dois destinos ao mesmo tempo.
        em_voo = [s for s in (await status_pedidos(sql)).values() if s == "em_voo"]
        assert len(em_voo) <= 1
        return (await sql("SELECT status FROM rotas"))[0]["status"] == "concluida"
    await esperar(concluida)

    assert set((await status_pedidos(sql)).values()) == {"entregue"}
    drone = (await sql("SELECT * FROM drones"))[0]
    assert drone["status"] == "aguardando" and drone["missoes_realizadas"] == 1
    assert drone["latitude_atual"] == pytest.approx(-19.9167, abs=1e-6)
    assert drone["bateria_pct"] == pytest.approx(
        1 - rota["distancia_km"] / drone["autonomia_max_km"], abs=0.01)

    historico = await sql("SELECT * FROM historico_entregas ORDER BY id")
    assert [h["pedido_id"] for h in historico] == rota["pedido_ids"]
    assert sum(h["distancia_km"] for h in historico) == pytest.approx(rota["distancia_km"], abs=0.01)
    tempos = [h["tempo_real_min"] for h in historico]
    assert tempos == sorted(tempos) and tempos[-1] < rota["tempo_min"]

    kpis = (await api.get("/historico/kpis")).json()
    assert kpis["total_entregas"] == 3


async def test_abortar_em_voo_devolve_pedidos_e_drone_volta(api, cenario, sql, simulacao_rapida, monkeypatch):
    from server.services import simulacao_voo
    monkeypatch.setattr(simulacao_voo, "SIMULACAO_TEMPO_MULTIPLICADOR", 100.0)
    rota = (await calcular(api))["rotas"][0]
    await api.post(f"/rotas/{rota['id']}/despachar")

    async def uma_entrega():
        return "entregue" in (await status_pedidos(sql)).values()
    await esperar(uma_entrega)

    r = await api.patch(f"/rotas/{rota['id']}/abortar", json={"motivo": "teste"})
    assert r.status_code == 200, r.text
    status = list((await status_pedidos(sql)).values())
    assert status.count("entregue") >= 1 and status.count("pendente") >= 1
    assert status.count("entregue") + status.count("pendente") == 3

    async def drone_pousou():
        return (await sql("SELECT status FROM drones"))[0]["status"] == "aguardando"
    await esperar(drone_pousou)
    assert (await api.patch(f"/rotas/{rota['id']}/abortar", json={})).status_code == 409


async def test_missao_interrompida_e_retomada(api, cenario, sql, simulacao_rapida, monkeypatch):
    from server.services import simulacao_voo
    monkeypatch.setattr(simulacao_voo, "SIMULACAO_TEMPO_MULTIPLICADOR", 100.0)
    rota = (await calcular(api))["rotas"][0]
    await api.post(f"/rotas/{rota['id']}/despachar")

    async def uma_entrega():
        return "entregue" in (await status_pedidos(sql)).values()
    await esperar(uma_entrega)

    await simulacao_voo.encerrar_simulacoes()          # a API caiu
    antes = (await sql("SELECT bateria_pct FROM drones"))[0]["bateria_pct"]
    assert await simulacao_voo.retomar_simulacoes() == 1

    async def concluida():
        return (await sql("SELECT status FROM rotas"))[0]["status"] == "concluida"
    await esperar(concluida)
    assert (await sql("SELECT count(*) AS n FROM historico_entregas"))[0]["n"] == 3
    assert (await sql("SELECT bateria_pct FROM drones"))[0]["bateria_pct"] < antes


async def test_conclusao_manual_apos_entrega_parcial(api, cenario, sql):
    rota = (await calcular(api))["rotas"][0]
    await api.post(f"/rotas/{rota['id']}/despachar")
    primeiro = rota["pedido_ids"][0]
    # Entrega manual só vale para o pedido que é o destino atual do drone.
    assert (await api.patch(f"/pedidos/{primeiro}/entregar")).status_code == 409
    await api.post("/telemetria/", json={
        "drone_id": "DP-01", "latitude": -19.918, "longitude": -43.936,
        "bateria_pct": 0.9, "velocidade_ms": 10, "status": "em_voo"})
    assert (await api.patch(f"/pedidos/{primeiro}/entregar")).status_code == 200
    r = await api.patch(f"/rotas/{rota['id']}/concluir")
    assert r.status_code == 200, r.text
    assert (await sql("SELECT count(*) AS n FROM historico_entregas"))[0]["n"] == 3


# ── Velocidade da simulação ──────────────────────────────────────────────────

async def test_velocidade_escolhida_no_despacho(api, cenario, simulacao_rapida):
    rota = (await calcular(api))["rotas"][0]["id"]
    assert (await api.post(f"/rotas/{rota}/despachar", json={"velocidade_simulacao": 0})).status_code == 422
    r = await api.post(f"/rotas/{rota}/despachar", json={"velocidade_simulacao": 20})
    assert r.status_code == 200 and r.json()["velocidade_simulacao"] == 20
    assert (await api.get(f"/rotas/{rota}")).json()["velocidade_simulacao"] == 20


async def test_acelerar_durante_o_voo_nao_distorce_o_historico(
    api, cenario, sql, simulacao_rapida
):
    from server.services import simulacao_voo

    rota = (await calcular(api))["rotas"][0]
    caminho = f"/rotas/{rota['id']}/velocidade-simulacao"
    assert (await api.patch(caminho, json={"velocidade_simulacao": 10})).status_code == 409  # no solo

    await api.post(f"/rotas/{rota['id']}/despachar", json={"velocidade_simulacao": 1})
    await asyncio.sleep(0.3)
    assert "entregue" not in (await status_pedidos(sql)).values()

    r = await api.patch(caminho, json={"velocidade_simulacao": 100})
    assert r.status_code == 200 and r.json()["velocidade_simulacao"] == 100
    assert (await api.patch(caminho, json={"velocidade_simulacao": 101})).status_code == 422

    async def concluida():
        return (await sql("SELECT status FROM rotas"))[0]["status"] == "concluida"
    await esperar(concluida)

    # O último pedido é entregue no tempo previsto, menos a volta ao depósito.
    tempos = [h["tempo_real_min"] for h in await sql("SELECT tempo_real_min FROM historico_entregas ORDER BY id")]
    registros = await sql("SELECT waypoints_json FROM rotas")
    plano = simulacao_voo.plano_da_rota(
        SimpleNamespace(id=1, waypoints_json=registros[0]["waypoints_json"], pedido_ids=rota["pedido_ids"]),
        SimpleNamespace(velocidade_ms=10.0))
    assert tempos == [pytest.approx(plano.instante_entrega(i) / 60, abs=0.01) for i in range(3)]
