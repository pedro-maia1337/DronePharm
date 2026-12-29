# =============================================================================
# tests/test_suite_algoritmos.py
# Clarke-Wright, 2-opt, algoritmo genético, custo e restrições
# =============================================================================
import random
from datetime import datetime, timedelta, timezone

import pytest

from algorithms.algoritmo_genetico import otimizar_rotas
from algorithms.clarke_wright import ClarkeWright
from algorithms.custo import calcular_custo, estimar_energia_wh, estimar_tempo_rota_s, tempos_chegada_s
from algorithms.distancia import construir_matriz_distancias, distancia_rota
from algorithms.two_opt import aplicar_2opt, ganho_2opt
from models.drone import Drone
from models.pedido import Coordenada, Pedido

AGORA = datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc)
DEPOSITO = Coordenada(-19.9167, -43.9345)


def _pedidos(n, semente=1, raio=0.02, **extra):
    rng = random.Random(semente)
    return [
        Pedido(
            id=i,
            coordenada=Coordenada(
                DEPOSITO.latitude + rng.uniform(-raio, raio),
                DEPOSITO.longitude + rng.uniform(-raio, raio),
            ),
            peso_kg=extra.get("peso_kg", 0.3),
            prioridade=extra.get("prioridade", 2),
            janela_fim=extra.get("janela_fim", AGORA + timedelta(hours=8)),
        )
        for i in range(1, n + 1)
    ]


def _resolver(pedidos, drone=None, vento_ms=0.0):
    cw = ClarkeWright(drone or Drone(id="D"), pedidos, vento_ms=vento_ms, deposito=DEPOSITO, agora=AGORA)
    return cw, cw.resolver()


class TestDoisOpt:
    @pytest.mark.parametrize("semente", range(5))
    def test_ganho_incremental_igual_a_diferenca_de_distancia(self, semente):
        matriz = construir_matriz_distancias(_pedidos(7, semente), DEPOSITO)
        rota = list(range(1, 8))
        antes = distancia_rota(rota, matriz)
        for i in range(-1, 6):
            for j in range(i + 2, 7):
                invertida = rota[:i + 1] + rota[i + 1:j + 1][::-1] + rota[j + 1:]
                depois = distancia_rota(invertida, matriz)
                assert ganho_2opt(rota, i, j, matriz) == pytest.approx(antes - depois, abs=1e-9)

    def test_busca_local_nao_deixa_melhoria_pendente(self):
        matriz = construir_matriz_distancias(_pedidos(9, 2), DEPOSITO)
        rota = aplicar_2opt([5, 1, 9, 3, 7, 2, 8, 4, 6], matriz, max_iter=None)
        assert sorted(rota) == list(range(1, 10))
        assert all(ganho_2opt(rota, i, j, matriz) <= 1e-9
                   for i in range(-1, 8) for j in range(i + 2, 9))


class TestCusto:
    def test_tempo_e_distancia_mais_pouso(self):
        pedidos = _pedidos(3)
        matriz = construir_matriz_distancias(pedidos, DEPOSITO)
        rota = [1, 2, 3]
        drone = Drone(id="D", velocidade_ms=12.0)
        esperado = distancia_rota(rota, matriz) * 1000 / 12.0 + 3 * 30
        assert estimar_tempo_rota_s(rota, matriz, drone) == pytest.approx(esperado)

    def test_chegadas_sao_crescentes_e_terminam_antes_da_rota(self):
        matriz = construir_matriz_distancias(_pedidos(4), DEPOSITO)
        chegadas = tempos_chegada_s([1, 2, 3, 4], matriz, Drone(id="D"))
        assert chegadas == sorted(chegadas)
        assert chegadas[-1] < estimar_tempo_rota_s([1, 2, 3, 4], matriz, Drone(id="D"))

    def test_energia_segue_o_modelo_do_artigo(self):
        matriz = construir_matriz_distancias(_pedidos(2), DEPOSITO)
        drone = Drone(id="D", capacidade_max_kg=2.0)
        distancia = distancia_rota([1, 2], matriz)
        # E = D · 15 · (1 + 0,30·carga/Q) · (1 + 0,08·(w − 5))
        assert estimar_energia_wh([1, 2], matriz, 1.0, 10.0, drone) == pytest.approx(
            distancia * 15 * 1.15 * 1.40, rel=1e-6)

    def test_drone_mais_rapido_reduz_o_custo(self):
        pedidos = _pedidos(4)
        matriz = construir_matriz_distancias(pedidos, DEPOSITO)
        mapa = {p.id: p for p in pedidos}
        lento, rapido = (
            calcular_custo([1, 2, 3, 4], matriz, mapa, 1.2, 0.0, drone=Drone(id="D", velocidade_ms=v), agora=AGORA)
            for v in (8.0, 20.0)
        )
        assert rapido < lento


class TestClarkeWright:
    @pytest.mark.parametrize("semente", range(4))
    def test_cada_pedido_aparece_uma_vez_e_restricoes_valem(self, semente):
        pedidos = _pedidos(15, semente)
        drone = Drone(id="D")
        cw, rotas = _resolver(pedidos, drone)
        assert sorted(i for r in rotas for i in r) == [p.id for p in pedidos]
        for rota in rotas:
            assert sum(cw.pedidos_mapa[i].peso_kg for i in rota) <= drone.capacidade_max_kg
            assert distancia_rota(rota, cw.matriz) <= drone.autonomia_max_km

    def test_vento_reduz_o_alcance(self):
        pedidos = _pedidos(12, raio=0.03)
        _, sem_vento = _resolver(pedidos)
        cw, com_vento = _resolver(pedidos, vento_ms=12.0)
        assert len(com_vento) >= len(sem_vento)
        voaveis = [r for r in com_vento if cw.verificador.verificar(r, 12.0, AGORA).voavel]
        for rota in voaveis:
            assert distancia_rota(rota, cw.matriz) <= cw.verificador.drone.autonomia_max_km / 1.56 + 1e-9

    def test_pedido_inalcancavel_fica_isolado_e_nao_voavel(self):
        pedidos = _pedidos(3)
        pedidos.append(Pedido(id=99, coordenada=Coordenada(-20.5, -44.5), peso_kg=0.2,
                              janela_fim=AGORA + timedelta(hours=8)))
        cw, rotas = _resolver(pedidos)
        assert [4] in rotas   # índice 4 = pedido 99
        objetos = cw.para_objetos_rota(rotas)
        for rota in objetos:
            assert rota.voavel == (99 not in [p.id for p in rota.pedidos])
            assert bool(rota.restricoes) == (not rota.voavel)


class TestRestricoes:
    def test_urgente_atrasado_e_inviavel_mas_pode_voar(self):
        pedidos = _pedidos(1, prioridade=1, janela_fim=AGORA + timedelta(seconds=5))
        cw, _ = _resolver(pedidos)
        resultado = cw.verificador.verificar([1], 0.0, AGORA)
        assert not resultado.viavel
        assert resultado.voavel

    def test_vento_acima_do_limite_nao_pode_voar(self):
        cw, _ = _resolver(_pedidos(1))
        assert not cw.verificador.verificar([1], 12.5, AGORA).voavel


class TestAlgoritmoGenetico:
    @pytest.mark.parametrize("semente", range(3))
    def test_nunca_piora_o_clarke_wright(self, semente):
        random.seed(semente)
        cw, rotas = _resolver(_pedidos(12, semente, peso_kg=0.15))
        resultados = otimizar_rotas(
            rotas, cw.verificador, cw.pedidos_mapa, cw.matriz, 0.0, geracoes=60, agora=AGORA)

        def custo(rota):
            carga = sum(cw.pedidos_mapa[i].peso_kg for i in rota)
            return calcular_custo(rota, cw.matriz, cw.pedidos_mapa, carga, 0.0,
                                  drone=cw.verificador.drone, agora=AGORA)

        for original, resultado in zip(rotas, resultados):
            assert sorted(resultado.sequencia) == sorted(original)
            assert custo(resultado.sequencia) <= custo(original) + 1e-9
            assert 0 <= resultado.geracoes <= 60

    def test_encontra_o_otimo_em_rota_pequena(self):
        from itertools import permutations
        random.seed(0)
        pedidos = _pedidos(6, 3, raio=0.01)
        cw, _ = _resolver(pedidos)
        resultado = otimizar_rotas(
            [[1, 2, 3, 4, 5, 6]], cw.verificador, cw.pedidos_mapa, cw.matriz, 0.0, agora=AGORA)[0]
        melhor = min(distancia_rota(list(p), cw.matriz) for p in permutations(range(1, 7)))
        assert distancia_rota(resultado.sequencia, cw.matriz) == pytest.approx(melhor, rel=0.01)

    @pytest.mark.parametrize("rota", [[], [1]])
    def test_rotas_triviais(self, rota):
        cw, _ = _resolver(_pedidos(2))
        resultado = otimizar_rotas([rota], cw.verificador, cw.pedidos_mapa, cw.matriz, 0.0, agora=AGORA)[0]
        assert resultado.sequencia == rota
