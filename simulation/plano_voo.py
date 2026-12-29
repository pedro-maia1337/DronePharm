# =============================================================================
# simulation/plano_voo.py
# Cinemática de uma rota: onde o drone está em cada instante
#
# Usa o mesmo modelo de tempo da otimização (algorithms/custo.py):
#   T = distância / velocidade + tempo de pouso em cada entrega
# de modo que o voo simulado dura exatamente o tempo previsto para a rota.
# =============================================================================

from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass
from typing import List, Sequence

from algorithms.distancia import haversine
from models.pedido import Coordenada


@dataclass(frozen=True)
class PontoVoo:
    latitude: float
    longitude: float
    altitude_m: float = 0.0

    @property
    def coordenada(self) -> Coordenada:
        return Coordenada(self.latitude, self.longitude)


@dataclass(frozen=True)
class EstadoVoo:
    """Situação do drone em um instante da missão."""
    ponto: PontoVoo
    direcao_graus: float
    velocidade_ms: float      # 0 durante o pouso e no fim da missão
    distancia_m: float        # percorrida desde a decolagem
    entregas_feitas: int
    concluido: bool


def rumo_graus(origem: PontoVoo, destino: PontoVoo) -> float:
    """Rumo inicial (0 = norte, 90 = leste) do trajeto entre dois pontos."""
    lat1, lat2 = math.radians(origem.latitude), math.radians(destino.latitude)
    dlon = math.radians(destino.longitude - origem.longitude)
    leste = math.sin(dlon) * math.cos(lat2)
    norte = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dlon)
    return (math.degrees(math.atan2(leste, norte)) + 360.0) % 360.0


class PlanoVoo:
    """
    Trajetória de uma missão em velocidade constante.

    O primeiro e o último ponto são a decolagem e o pouso final; cada ponto
    intermediário é uma entrega, com `tempo_pouso_s` de parada.
    """

    def __init__(self, pontos: Sequence[PontoVoo], velocidade_ms: float, tempo_pouso_s: float):
        if len(pontos) < 2:
            raise ValueError("O plano de voo precisa de pelo menos dois pontos.")
        if velocidade_ms <= 0:
            raise ValueError("A velocidade do drone deve ser positiva.")

        self.pontos        = list(pontos)
        self.velocidade_ms = velocidade_ms
        self.tempo_pouso_s = tempo_pouso_s

        self._trechos_m: List[float] = [
            haversine(a.coordenada, b.coordenada) * 1000.0
            for a, b in zip(self.pontos, self.pontos[1:])
        ]
        # Início de cada trecho: instante e distância acumulada.
        self._partidas_s: List[float] = []
        self._acumulado_m: List[float] = []
        tempo = distancia = 0.0
        for trecho_m in self._trechos_m:
            self._partidas_s.append(tempo)
            self._acumulado_m.append(distancia)
            tempo += trecho_m / velocidade_ms + tempo_pouso_s
            distancia += trecho_m

        self.distancia_total_m = distancia
        self.duracao_s = tempo - tempo_pouso_s   # o último ponto não tem parada

    @property
    def num_entregas(self) -> int:
        return len(self.pontos) - 2

    def estado(self, tempo_s: float) -> EstadoVoo:
        """Estado do drone `tempo_s` segundos após a decolagem."""
        if tempo_s >= self.duracao_s:
            return EstadoVoo(
                ponto=self.pontos[-1],
                direcao_graus=rumo_graus(self.pontos[-2], self.pontos[-1]),
                velocidade_ms=0.0,
                distancia_m=self.distancia_total_m,
                entregas_feitas=self.num_entregas,
                concluido=True,
            )

        tempo_s = max(0.0, tempo_s)
        # A entrega k termina quando o trecho k+1 começa.
        trecho = bisect_right(self._partidas_s, tempo_s) - 1
        origem, destino = self.pontos[trecho], self.pontos[trecho + 1]
        comprimento = self._trechos_m[trecho]
        percorrido = min(comprimento, (tempo_s - self._partidas_s[trecho]) * self.velocidade_ms)
        f = percorrido / comprimento if comprimento > 0 else 1.0

        return EstadoVoo(
            ponto=PontoVoo(
                origem.latitude   + f * (destino.latitude   - origem.latitude),
                origem.longitude  + f * (destino.longitude  - origem.longitude),
                origem.altitude_m + f * (destino.altitude_m - origem.altitude_m),
            ),
            direcao_graus=rumo_graus(origem, destino),
            velocidade_ms=self.velocidade_ms if f < 1.0 else 0.0,
            distancia_m=self._acumulado_m[trecho] + percorrido,
            entregas_feitas=trecho,
            concluido=False,
        )

    def instante_entrega(self, indice: int) -> float:
        """Segundos entre a decolagem e o fim da parada da entrega `indice` (0-based)."""
        return self._partidas_s[indice + 1]

    def tempo_na_posicao(self, entregas_feitas: int, latitude: float, longitude: float) -> float:
        """
        Instante da missão correspondente a uma posição conhecida do drone.

        Usado para retomar uma missão interrompida: `entregas_feitas` indica o
        trecho, e a distância até o próximo ponto indica o avanço nele.
        """
        trecho = min(max(0, entregas_feitas), len(self._trechos_m) - 1)
        comprimento = self._trechos_m[trecho]
        falta = haversine(
            Coordenada(latitude, longitude), self.pontos[trecho + 1].coordenada
        ) * 1000.0
        percorrido = min(comprimento, max(0.0, comprimento - falta))
        return self._partidas_s[trecho] + percorrido / self.velocidade_ms
