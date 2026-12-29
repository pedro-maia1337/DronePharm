# =============================================================================
# constraints/verificador.py
# Verificação das restrições operacionais de uma rota
#
# Capacidade, autonomia e vento são limites físicos: uma rota que os viola não
# pode voar (`voavel = False`). A janela de um pedido urgente é um requisito de
# serviço: a rota atrasada ainda pode, e deve, ser voada.
# =============================================================================

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional

from algorithms.custo import tempos_chegada_s
from algorithms.distancia import distancia_rota
from config.settings import (
    GA_PENALIDADE_AUTONOMIA, GA_PENALIDADE_CAPACIDADE, GA_PENALIDADE_PRIORIDADE,
    GA_PENALIDADE_VENTO, VENTO_MAX_OPERACIONAL_MS,
)
from models.drone import Drone
from models.pedido import Pedido
from server.utils.datetime_utils import ensure_datetime_utc, utc_now


@dataclass
class ResultadoVerificacao:
    """Resultado detalhado da verificação de restrições de uma rota."""
    viola_capacidade:    bool  = False
    viola_autonomia:     bool  = False
    viola_prioridade:    bool  = False
    viola_vento:         bool  = False
    carga_total_kg:      float = 0.0
    distancia_total_km:  float = 0.0
    penalidade_total:    float = 0.0
    mensagens:           List[str] = field(default_factory=list)

    @property
    def viavel(self) -> bool:
        """Nenhuma restrição violada."""
        return self.penalidade_total == 0.0

    @property
    def voavel(self) -> bool:
        """Nenhum limite físico violado (o prazo pode estar comprometido)."""
        return not (self.viola_capacidade or self.viola_autonomia or self.viola_vento)

    def __repr__(self) -> str:
        status = "✓ Viável" if self.viavel else "✗ Inviável"
        msgs   = " | ".join(self.mensagens) or "Sem restrições violadas"
        return f"[{status}] {msgs} | Penalidade: {self.penalidade_total:.0f}"


class Verificador:
    """
    Verifica se uma rota (índices 1-based de pedidos) respeita o drone.

    Uso
    ---
    verificador = Verificador(drone, pedidos, matriz)
    if verificador.verificar(sequencia).viavel: ...
    """

    def __init__(self, drone: Drone, pedidos: List[Pedido], matriz):
        self.drone        = drone
        self.pedidos      = pedidos
        self.matriz       = matriz
        self.pedidos_mapa = {i + 1: p for i, p in enumerate(pedidos)}

    def verificar(
        self,
        sequencia: List[int],
        vento_ms: float = 0.0,
        agora: Optional[datetime] = None,
    ) -> ResultadoVerificacao:
        """Executa todas as verificações para a sequência."""
        resultado = ResultadoVerificacao()
        self._checar_capacidade(sequencia, resultado)
        self._checar_autonomia(sequencia, resultado, vento_ms)
        self._checar_prioridade(sequencia, resultado, agora or utc_now())
        self._checar_vento(resultado, vento_ms)
        return resultado

    def penalidade(
        self,
        sequencia: List[int],
        vento_ms: float = 0.0,
        agora: Optional[datetime] = None,
    ) -> float:
        """Penalidade total, usada pela aptidão do Algoritmo Genético."""
        return self.verificar(sequencia, vento_ms, agora).penalidade_total

    # ------------------------------------------------------------------
    def _checar_capacidade(self, sequencia: List[int], resultado: ResultadoVerificacao):
        carga  = sum(self.pedidos_mapa[i].peso_kg for i in sequencia)
        limite = self.drone.capacidade_max_kg
        resultado.carga_total_kg = carga

        if carga > limite + 1e-9:
            resultado.viola_capacidade  = True
            resultado.penalidade_total += GA_PENALIDADE_CAPACIDADE
            resultado.mensagens.append(
                f"Capacidade excedida em {carga - limite:.2f}kg ({carga:.2f}/{limite}kg)"
            )

    def _checar_autonomia(
        self, sequencia: List[int], resultado: ResultadoVerificacao, vento_ms: float
    ):
        dist_km   = distancia_rota(sequencia, self.matriz)
        autonomia = self.drone.autonomia_com_vento_km(vento_ms)
        resultado.distancia_total_km = dist_km

        if dist_km > autonomia + 1e-9:
            resultado.viola_autonomia   = True
            resultado.penalidade_total += GA_PENALIDADE_AUTONOMIA
            resultado.mensagens.append(
                f"Autonomia excedida em {dist_km - autonomia:.2f}km "
                f"({dist_km:.2f}/{autonomia:.2f}km)"
            )

    def _checar_prioridade(
        self, sequencia: List[int], resultado: ResultadoVerificacao, agora: datetime
    ):
        """Pedidos urgentes: compara a chegada a cada um com o fim da sua janela."""
        chegadas = tempos_chegada_s(sequencia, self.matriz, self.drone)
        for idx, chegada_s in zip(sequencia, chegadas):
            pedido = self.pedidos_mapa[idx]
            if not pedido.urgente or pedido.janela_fim is None:
                continue
            restante_s = (ensure_datetime_utc(pedido.janela_fim) - agora).total_seconds()
            if chegada_s > restante_s:
                resultado.viola_prioridade  = True
                resultado.penalidade_total += GA_PENALIDADE_PRIORIDADE
                resultado.mensagens.append(
                    f"Pedido urgente #{pedido.id} fora da janela "
                    f"(precisa de {chegada_s:.0f}s, restam {restante_s:.0f}s)"
                )

    def _checar_vento(self, resultado: ResultadoVerificacao, vento_ms: float):
        if vento_ms > VENTO_MAX_OPERACIONAL_MS:
            resultado.viola_vento       = True
            resultado.penalidade_total += GA_PENALIDADE_VENTO
            resultado.mensagens.append(
                f"Vento acima do limite operacional: {vento_ms:.1f}m/s "
                f"(máx: {VENTO_MAX_OPERACIONAL_MS}m/s)"
            )
