"""Cinemática da missão e previsão de chegada."""
from types import SimpleNamespace

import pytest

from server.services.eta import eta_direto_s, etas_na_rota_s
from simulation.plano_voo import PlanoVoo, PontoVoo, rumo_graus

BASE = PontoVoo(-19.90, -43.90, 60)
A = PontoVoo(-19.91, -43.90, 60)
B = PontoVoo(-19.91, -43.91, 60)


@pytest.fixture
def plano():
    return PlanoVoo([BASE, A, B, BASE], velocidade_ms=10.0, tempo_pouso_s=30.0)


def test_duracao_e_voo_mais_paradas(plano):
    assert plano.num_entregas == 2
    assert plano.duracao_s == pytest.approx(plano.distancia_total_m / 10 + 60)


def test_decolagem_pouso_e_fim(plano):
    inicio = plano.estado(0)
    assert inicio.ponto == BASE and inicio.entregas_feitas == 0 and not inicio.concluido

    chegada_a = 1111.95 / 10
    pousado = plano.estado(chegada_a + 15)
    assert pousado.velocidade_ms == 0 and pousado.entregas_feitas == 0
    assert pousado.ponto.latitude == pytest.approx(A.latitude)
    assert plano.estado(chegada_a + 31).entregas_feitas == 1

    fim = plano.estado(plano.duracao_s)
    assert fim.concluido and fim.ponto == BASE and fim.entregas_feitas == 2
    assert fim.distancia_m == pytest.approx(plano.distancia_total_m)


def test_distancia_nunca_diminui(plano):
    distancias = [plano.estado(t).distancia_m for t in range(0, int(plano.duracao_s) + 5)]
    assert distancias == sorted(distancias)


def test_retomada_volta_ao_mesmo_instante(plano):
    for t in (20.0, 170.0, 300.0):
        estado = plano.estado(t)
        if estado.velocidade_ms == 0:
            continue
        retomado = plano.tempo_na_posicao(
            estado.entregas_feitas, estado.ponto.latitude, estado.ponto.longitude)
        assert retomado == pytest.approx(t, abs=0.5)


@pytest.mark.parametrize("destino, rumo", [
    (PontoVoo(-19.80, -43.90), 0), (PontoVoo(-19.90, -43.80), 90),
    (PontoVoo(-20.00, -43.90), 180), (PontoVoo(-19.90, -44.00), 270),
])
def test_rumo(destino, rumo):
    assert rumo_graus(BASE, destino) == pytest.approx(rumo, abs=0.1)


def test_plano_invalido():
    with pytest.raises(ValueError):
        PlanoVoo([BASE], 10, 30)
    with pytest.raises(ValueError):
        PlanoVoo([BASE, A], 0, 30)


def test_eta_direto():
    assert 10 <= eta_direto_s(0.0, 0.0, 0.001, 0.0, 10.0) <= 12
    assert eta_direto_s(None, 0.0, 0.001, 0.0, 10.0) is None
    assert eta_direto_s(0.0, 0.0, 0.001, 0.0, 0.0) is None


def test_eta_na_rota_soma_trechos_e_paradas():
    pedidos = [SimpleNamespace(id=1, latitude=0.001, longitude=0.0),
               SimpleNamespace(id=2, latitude=0.002, longitude=0.0)]
    etas = etas_na_rota_s(0.0, 0.0, pedidos, 10.0, tempo_pouso_s=30.0)
    assert etas[2] == pytest.approx(2 * etas[1] + 30, abs=2)
