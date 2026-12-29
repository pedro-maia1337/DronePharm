"""Telemetria externa, cancelamento, retorno e consultas, com banco real."""
from datetime import datetime

import pytest

from tests.integracao.ajuda import calcular, esperar, status_pedidos

pytestmark = pytest.mark.asyncio


# ── Telemetria externa ───────────────────────────────────────────────────────

async def test_telemetria_parada_nao_inicia_rota_calculada(api, cenario, sql):
    await calcular(api)
    base = {"drone_id": "DP-01", "latitude": -19.9167, "longitude": -43.9345, "bateria_pct": 1}
    r = await api.post("/telemetria/", json={**base, "velocidade_ms": 0, "status": "aguardando"})
    assert r.status_code == 201, r.text
    assert (await sql("SELECT status FROM rotas"))[0]["status"] == "calculada"

    r = await api.post("/telemetria/", json={**base, "velocidade_ms": 9, "status": "em_voo", "direcao": 90})
    assert r.status_code == 201 and r.json()["direcao"] == 90
    assert (await sql("SELECT status FROM rotas"))[0]["status"] == "em_execucao"
    assert sorted((await status_pedidos(sql)).values()) == ["despachado", "despachado", "em_voo"]


async def test_previsao_de_entrega_e_cumulativa(api, cenario, sql):
    rota = (await calcular(api))["rotas"][0]
    await api.post("/telemetria/", json={
        "drone_id": "DP-01", "latitude": -19.9167, "longitude": -43.9345,
        "bateria_pct": 1, "velocidade_ms": 10, "status": "em_voo"})
    previsoes = {r["id"]: r["estimativa_entrega_em"]
                 for r in await sql("SELECT id, estimativa_entrega_em FROM pedidos")}
    em_ordem = [previsoes[i] for i in rota["pedido_ids"]]
    assert all((b - a).total_seconds() > 30 for a, b in zip(em_ordem, em_ordem[1:]))


# ── Cancelamento e retorno ───────────────────────────────────────────────────

async def test_cancelar_pedido_calculado_aborta_rota(api, cenario, sql):
    rota = (await calcular(api))["rotas"][0]
    alvo = cenario["ids"][0]
    r = await api.patch(f"/pedidos/{alvo}/cancelar")
    assert r.status_code == 200, r.text
    assert r.json()["rota_abortada"] == rota["id"]
    status = await status_pedidos(sql)
    assert status.pop(alvo) == "cancelado"
    assert set(status.values()) == {"pendente"}
    assert (await sql("SELECT status FROM drones"))[0]["status"] == "aguardando"


async def test_cancelar_pedido_em_missao_retorna_409(api, cenario):
    rota = (await calcular(api))["rotas"][0]
    await api.post(f"/rotas/{rota['id']}/despachar")
    assert (await api.patch(f"/pedidos/{cenario['ids'][0]}/cancelar")).status_code == 409


async def test_retorno_de_emergencia_aborta_missao(api, cenario, sql, simulacao_rapida):
    assert (await api.post("/frota/DP-01/retornar")).status_code == 409   # está no solo
    rota = (await calcular(api))["rotas"][0]
    await api.post(f"/rotas/{rota['id']}/despachar")
    r = await api.post("/frota/DP-01/retornar")
    assert r.status_code == 200, r.text
    assert r.json()["rota_abortada"] == rota["id"]
    assert (await sql("SELECT status FROM rotas"))[0]["status"] == "abortada"


async def test_retorno_simulado_termina_no_deposito(api, cenario, sql, simulacao_rapida):
    await sql("UPDATE drones SET status='emergencia', latitude_atual=-19.93, longitude_atual=-43.95")
    assert (await api.post("/frota/DP-01/retornar")).status_code == 200

    async def pousou():
        return (await sql("SELECT status FROM drones"))[0]["status"] == "aguardando"
    await esperar(pousou)
    assert (await sql("SELECT latitude_atual FROM drones"))[0]["latitude_atual"] == pytest.approx(-19.9167)


# ── Leitura ──────────────────────────────────────────────────────────────────

async def test_kpis_sem_historico_retornam_zero(api, banco):
    kpis = (await api.get("/historico/kpis")).json()
    assert kpis["total_entregas"] == 0 and kpis["taxa_pontualidade_pct"] == 0
    assert (await api.get("/historico/kpis/farmacias")).json()["total"] == 0


async def test_kpis_calculam_pontualidade(api, cenario, sql):
    a, b, _ = cenario["ids"]
    rota = (await calcular(api))["rotas"][0]["id"]
    await sql(
        "INSERT INTO historico_entregas (pedido_id, rota_id, drone_id, farmacia_id, prioridade, peso_kg,"
        " distancia_km, tempo_real_min, entregue_no_prazo, criado_em) VALUES"
        " (:a,:r,'DP-01',:f,2,0.5,2,10,true,now()), (:b,:r,'DP-01',:f,2,0.5,4,20,false,now())",
        a=a, b=b, r=rota, f=cenario["deposito"]["id"])
    kpis = (await api.get("/historico/kpis")).json()
    assert kpis["taxa_pontualidade_pct"] == 50 and kpis["tempo_medio_min"] == 15
    farmacias = (await api.get("/historico/kpis/farmacias")).json()["farmacias"]
    assert farmacias[0]["total_entregas"] == 2


async def test_log_com_referencia_inexistente_retorna_422(api, banco):
    r = await api.post("/logs/", json={
        "nivel": "INFO", "categoria": "SISTEMA", "mensagem": "x", "drone_id": "NAO-EXISTE"})
    assert r.status_code == 422


async def test_todas_as_consultas_respondem_com_fuso(api, cenario):
    rota = (await calcular(api))["rotas"][0]
    await api.post(f"/rotas/{rota['id']}/despachar")
    await api.post("/telemetria/", json={
        "drone_id": "DP-01", "latitude": -19.918, "longitude": -43.936,
        "bateria_pct": 0.15, "velocidade_ms": 10, "status": "em_voo"})
    p = cenario["ids"][0]
    caminhos = [
        "/farmacias/", "/drones/", "/drones/disponiveis", "/pedidos/", "/pedidos/pendentes",
        f"/pedidos/{p}", f"/pedidos/{p}/ativo", "/rotas/historico", "/rotas/em-execucao", f"/rotas/{rota['id']}",
        "/telemetria/DP-01/ultima", "/telemetria/DP-01/historico", "/historico/",
        "/historico/kpis", "/historico/kpis/farmacias", "/historico/kpis/tempo-real",
        "/frota/status", "/frota/bateria", "/frota/alerta-bateria", "/frota/DP-01/resumo", "/logs/",
        "/mapa/pedidos", "/mapa/rotas", f"/mapa/rotas/{rota['id']}", "/mapa/frota", "/mapa/snapshot",
        "/monitoramento/snapshot",
    ]
    falhas = {}
    for caminho in caminhos:
        r = await api.get(caminho)
        if r.status_code != 200:
            falhas[caminho] = (r.status_code, r.text[:200])
            continue
        for valor in _datas(r.json()):
            assert datetime.fromisoformat(valor.replace("Z", "+00:00")).tzinfo, (caminho, valor)
    assert not falhas


def _datas(valor, chave=""):
    if isinstance(valor, dict):
        for k, v in valor.items():
            yield from _datas(v, k)
    elif isinstance(valor, list):
        for v in valor:
            yield from _datas(v, chave)
    elif isinstance(valor, str) and (chave.endswith("_em") or chave == "janela_fim"):
        yield valor
