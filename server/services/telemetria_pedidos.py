# =============================================================================
# server/services/telemetria_pedidos.py
# Efeito da telemetria sobre os pedidos da rota ativa do drone
#
# - Rota calculada + drone em movimento → a missão começou sem POST /despachar.
# - `em_voo` indica o destino atual: um pedido por vez, na ordem da rota. O
#   próximo só é promovido depois que o anterior é entregue.
# - A previsão de entrega de cada pedido considera as paradas anteriores.
# =============================================================================
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, Dict

from sqlalchemy.ext.asyncio import AsyncSession

from bd.repositories.pedido_repo import PedidoRepository
from bd.repositories.rota_repo import RotaRepository
from config.settings import (
    DRONE_VELOCIDADE_MS, VELOCIDADE_CONFIRMA_EM_VOO_MS,
)
from domain.pedido_estado import OperacaoTransicaoPedido, StatusPedido
from server.services.eta import etas_na_rota_s
from server.utils.datetime_utils import ensure_datetime_utc, utc_now

log = logging.getLogger(__name__)

# Só regrava a previsão quando ela muda mais que isto.
_TOLERANCIA_ETA_S = 10
_STATUS_FORA_DE_MISSAO = ("retornando", "carregando", "manutencao", "emergencia")


def _em_movimento(velocidade_ms: float, status: str) -> bool:
    if status == "em_voo":
        return True
    return velocidade_ms >= VELOCIDADE_CONFIRMA_EM_VOO_MS and status not in _STATUS_FORA_DE_MISSAO


async def sincronizar_pedidos_apos_telemetria(
    db: AsyncSession,
    *,
    drone_id: str,
    latitude: float,
    longitude: float,
    velocidade_ms: float,
    status_payload: str,
    velocidade_cruzeiro_ms: float = DRONE_VELOCIDADE_MS,
) -> Dict[str, Any]:
    """
    Atualiza os pedidos da rota ativa e devolve o destino atual da missão:
    `pedido_id`, `status_missao`, `eta_seg` e `pedido_ids` ainda pendentes.
    """
    sem_missao = {"pedido_id": None, "pedido_ids": [], "eta_seg": None, "status_missao": None}
    rota_repo = RotaRepository(db)
    pedido_repo = PedidoRepository(db)

    rota = await rota_repo.buscar_ativa_por_drone(drone_id)
    if rota is None or not rota.pedido_ids:
        return sem_missao

    em_movimento = _em_movimento(velocidade_ms, status_payload)
    if rota.status == "calculada":
        if not em_movimento:
            return sem_missao   # drone parado não inicia uma rota que ninguém despachou
        log.info("Rota %s iniciada pela telemetria do drone %s.", rota.id, drone_id)
        await rota_repo.atualizar_status(rota.id, "em_execucao")
        await pedido_repo.atualizar_status_lote(
            ids=rota.pedido_ids,
            status=StatusPedido.DESPACHADO,
            operacao=OperacaoTransicaoPedido.TELEM_DESPACHO,
            drone_id=drone_id,
            rota_id=rota.id,
        )

    pendentes = [
        p for p in await pedido_repo.buscar_por_ids(rota.pedido_ids)
        if p.status in (StatusPedido.DESPACHADO, StatusPedido.EM_VOO)
    ]
    if not pendentes:
        return sem_missao

    # Parado em uma entrega, a velocidade instantânea é zero: usa a de cruzeiro.
    velocidade = (
        velocidade_ms if velocidade_ms >= VELOCIDADE_CONFIRMA_EM_VOO_MS
        else velocidade_cruzeiro_ms
    )
    ritmo = rota.velocidade_simulacao or 1.0   # previsão em tempo de relógio
    agora = utc_now()
    previsoes = {
        pedido_id: agora + timedelta(seconds=eta / ritmo)
        for pedido_id, eta in etas_na_rota_s(latitude, longitude, pendentes, velocidade).items()
    }

    atual = next((p for p in pendentes if p.status == StatusPedido.EM_VOO), None)
    if atual is None and em_movimento:
        atual = pendentes[0]
        await pedido_repo.atualizar_status_lote(
            ids=[atual.id],
            status=StatusPedido.EM_VOO,
            operacao=OperacaoTransicaoPedido.TELEM_EM_VOO,
            drone_id=drone_id,
            rota_id=rota.id,
            estimativa_entrega_em=previsoes[atual.id],
            latitude=latitude,
            longitude=longitude,
        )
    atual = atual or pendentes[0]

    for pedido in pendentes:
        anterior = pedido.estimativa_entrega_em
        if anterior is None or abs(
            (previsoes[pedido.id] - ensure_datetime_utc(anterior)).total_seconds()
        ) > _TOLERANCIA_ETA_S:
            await pedido_repo.atualizar_estimativa(pedido, previsoes[pedido.id])

    return {
        "pedido_id": atual.id,
        "pedido_ids": [p.id for p in pendentes],
        "eta_seg": max(0, int((previsoes[atual.id] - agora).total_seconds())),
        "status_missao": atual.status,
    }
