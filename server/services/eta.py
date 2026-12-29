# =============================================================================
# server/services/eta.py
# Previsão de chegada a partir da posição atual do drone
# =============================================================================
from __future__ import annotations

from typing import Any, Dict, Optional, Sequence

from algorithms.distancia import haversine
from config.settings import DRONE_TEMPO_POUSO_S
from models.pedido import Coordenada


def eta_direto_s(
    latitude: Optional[float],
    longitude: Optional[float],
    destino_latitude: float,
    destino_longitude: float,
    velocidade_ms: Optional[float],
) -> Optional[int]:
    """Segundos de voo em linha reta, ou None sem posição ou velocidade."""
    if latitude is None or longitude is None or not velocidade_ms or velocidade_ms <= 0:
        return None
    distancia_km = haversine(
        Coordenada(latitude, longitude),
        Coordenada(destino_latitude, destino_longitude),
    )
    return int(distancia_km * 1000.0 / velocidade_ms)


def etas_na_rota_s(
    latitude: float,
    longitude: float,
    pedidos_pendentes: Sequence[Any],
    velocidade_ms: float,
    tempo_pouso_s: float = DRONE_TEMPO_POUSO_S,
) -> Dict[int, int]:
    """
    Chegada prevista (s) a cada pedido ainda não entregue, na ordem de visita.

    Soma os trechos e as paradas anteriores: o segundo pedido da rota só é
    alcançado depois do primeiro.
    """
    etas: Dict[int, int] = {}
    atual = Coordenada(latitude, longitude)
    decorrido = 0.0
    for pedido in pedidos_pendentes:
        destino = Coordenada(pedido.latitude, pedido.longitude)
        decorrido += haversine(atual, destino) * 1000.0 / velocidade_ms
        etas[pedido.id] = int(decorrido)
        decorrido += tempo_pouso_s
        atual = destino
    return etas
