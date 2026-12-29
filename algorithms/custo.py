# =============================================================================
# algorithms/custo.py
# Função de custo multi-objetivo ponderada para avaliação de rotas
#
#   f(r) = 0,35·T/3600 + 0,25·E/150 + 0,20·D/20 + 0,20·P/3600
#
# T, E e P dependem do drone escolhido (velocidade, capacidade, consumo e tempo
# de pouso). Sem drone informado, valem os parâmetros padrão de settings.py.
# =============================================================================

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional

from algorithms.distancia import distancia_rota
from config.settings import (
    CUSTO_PESO_DISTANCIA, CUSTO_PESO_ENERGIA, CUSTO_PESO_PRIORIDADE, CUSTO_PESO_TEMPO,
    CUSTO_REF_DISTANCIA_KM, CUSTO_REF_ENERGIA_WH, CUSTO_REF_PENALIDADE_S, CUSTO_REF_TEMPO_S,
    PRIORIDADE_PESO_CUSTO,
)
from models.drone import Drone
from models.pedido import Pedido
from server.utils.datetime_utils import ensure_datetime_utc, utc_now

_DRONE_PADRAO = Drone(id="padrao")

_PESOS_PADRAO = {
    "tempo":      CUSTO_PESO_TEMPO,
    "energia":    CUSTO_PESO_ENERGIA,
    "distancia":  CUSTO_PESO_DISTANCIA,
    "prioridade": CUSTO_PESO_PRIORIDADE,
}


# =============================================================================
# ESTIMATIVAS DE TEMPO E ENERGIA
# =============================================================================

def estimar_tempo_rota_s(sequencia: List[int], matriz, drone: Optional[Drone] = None) -> float:
    """Tempo total da rota (s): voo de ida e volta mais um pouso por entrega."""
    drone = drone or _DRONE_PADRAO
    distancia_m = distancia_rota(sequencia, matriz) * 1000.0
    return distancia_m / drone.velocidade_ms + len(sequencia) * drone.tempo_pouso_s


def tempos_chegada_s(sequencia: List[int], matriz, drone: Optional[Drone] = None) -> List[float]:
    """
    Instante (s após a decolagem) em que cada pedido da sequência é entregue.

    Inclui os pousos das entregas anteriores e o da própria entrega.
    """
    drone = drone or _DRONE_PADRAO
    tempos: List[float] = []
    decorrido = 0.0
    anterior = 0
    for idx in sequencia:
        decorrido += float(matriz[anterior][idx]) * 1000.0 / drone.velocidade_ms
        decorrido += drone.tempo_pouso_s
        tempos.append(decorrido)
        anterior = idx
    return tempos


def estimar_energia_wh(
    sequencia: List[int],
    matriz,
    carga_kg: float = 0.0,
    vento_ms: float = 0.0,
    drone: Optional[Drone] = None,
) -> float:
    """
    Consumo de energia da rota (Wh): cresce com distância, carga e vento > 5 m/s.

    A carga é tratada como constante em toda a rota (limite superior), como no
    modelo do artigo.
    """
    drone = drone or _DRONE_PADRAO
    return drone.consumo_energia_wh(
        distancia_rota(sequencia, matriz), vento_ms=vento_ms, carga_kg=carga_kg
    )


# =============================================================================
# PENALIDADE DE PRIORIDADE
# =============================================================================

def penalidade_prioridade(
    sequencia: List[int],
    pedidos_mapa: Dict[int, Pedido],
    matriz,
    drone: Optional[Drone] = None,
    agora: Optional[datetime] = None,
) -> float:
    """
    Soma dos atrasos previstos (s), ponderados pela prioridade de cada pedido.

    Cada pedido é comparado com o tempo de chegada até ele, e não com o tempo
    total da rota; assim, entregar o urgente primeiro reduz a penalidade.
    """
    agora = agora or utc_now()
    penalidade = 0.0

    for idx, chegada_s in zip(sequencia, tempos_chegada_s(sequencia, matriz, drone)):
        pedido = pedidos_mapa.get(idx)
        if pedido is None or pedido.janela_fim is None:
            continue
        restante_s = (ensure_datetime_utc(pedido.janela_fim) - agora).total_seconds()
        atraso_s = chegada_s - restante_s
        if atraso_s > 0:
            penalidade += atraso_s * PRIORIDADE_PESO_CUSTO.get(pedido.prioridade, 1.0)

    return penalidade


# =============================================================================
# FUNÇÃO DE CUSTO
# =============================================================================

@dataclass(frozen=True)
class ComponentesCusto:
    """Valores brutos (sem normalização) que compõem o custo de uma rota."""
    tempo_s: float
    energia_wh: float
    distancia_km: float
    penalidade_s: float

    def total(self, pesos: Optional[Dict[str, float]] = None) -> float:
        p = pesos or _PESOS_PADRAO
        return (
            p["tempo"]        * self.tempo_s      / CUSTO_REF_TEMPO_S
            + p["energia"]    * self.energia_wh   / CUSTO_REF_ENERGIA_WH
            + p["distancia"]  * self.distancia_km / CUSTO_REF_DISTANCIA_KM
            + p["prioridade"] * self.penalidade_s / CUSTO_REF_PENALIDADE_S
        )


def _componentes(
    sequencia: List[int],
    matriz,
    pedidos_mapa: Dict[int, Pedido],
    carga_kg: float,
    vento_ms: float,
    drone: Optional[Drone],
    agora: Optional[datetime],
) -> ComponentesCusto:
    return ComponentesCusto(
        tempo_s=estimar_tempo_rota_s(sequencia, matriz, drone),
        energia_wh=estimar_energia_wh(sequencia, matriz, carga_kg, vento_ms, drone),
        distancia_km=distancia_rota(sequencia, matriz),
        penalidade_s=penalidade_prioridade(sequencia, pedidos_mapa, matriz, drone, agora),
    )


def calcular_custo(
    sequencia: List[int],
    matriz,
    pedidos_mapa: Dict[int, Pedido],
    carga_kg: float = 0.0,
    vento_ms: float = 0.0,
    pesos: Optional[Dict[str, float]] = None,
    drone: Optional[Drone] = None,
    agora: Optional[datetime] = None,
) -> float:
    """
    Custo normalizado da rota (menor = melhor). Rota vazia tem custo infinito.

    `agora` fixa o instante de decolagem usado nos prazos; informe-o ao comparar
    várias rotas para que todas sejam avaliadas no mesmo instante.
    """
    if not sequencia:
        return float("inf")
    return _componentes(
        sequencia, matriz, pedidos_mapa, carga_kg, vento_ms, drone, agora
    ).total(pesos)


def calcular_custo_detalhado(
    sequencia: List[int],
    matriz,
    pedidos_mapa: Dict[int, Pedido],
    carga_kg: float = 0.0,
    vento_ms: float = 0.0,
    drone: Optional[Drone] = None,
    agora: Optional[datetime] = None,
) -> dict:
    """Custo com o detalhamento de cada componente, para relatórios e persistência."""
    c = _componentes(sequencia, matriz, pedidos_mapa, carga_kg, vento_ms, drone, agora)
    return {
        "custo_total":    c.total() if sequencia else float("inf"),
        "distancia_km":   round(c.distancia_km, 4),
        "tempo_min":      round(c.tempo_s / 60, 2),
        "energia_wh":     round(c.energia_wh, 2),
        "pen_prioridade": round(c.penalidade_s, 2),
        "n_entregas":     len(sequencia),
        "carga_kg":       round(carga_kg, 3),
    }
