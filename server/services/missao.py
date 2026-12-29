# =============================================================================
# server/services/missao.py
# Encerramento de missões: entrega, conclusão, aborto e cancelamento
#
# Usado pela API e pela simulação, para que ambas gravem o mesmo histórico.
# Nenhuma função faz commit: quem chama define a transação.
# =============================================================================
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, List, Optional

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from bd.repositories.drone_repo import DroneRepository
from bd.repositories.historico_repo import HistoricoRepository
from bd.repositories.pedido_repo import PedidoRepository
from bd.repositories.rota_repo import RotaRepository
from domain.pedido_estado import (
    STATUS_TERMINAIS, OperacaoTransicaoPedido, StatusPedido,
)
from server.utils.datetime_utils import ensure_datetime_utc, utc_now

log = logging.getLogger(__name__)


async def _buscar_rota_aberta(db: AsyncSession, rota_id: int, acao: str) -> Any:
    rota = await RotaRepository(db).buscar_por_id(rota_id, bloquear=True)
    if not rota:
        raise HTTPException(status_code=404, detail=f"Rota {rota_id} não encontrada.")
    if rota.status in ("concluida", "abortada"):
        raise HTTPException(
            status_code=409,
            detail=f"Rota {rota_id} está '{rota.status}' e não pode ser {acao}.",
        )
    return rota


async def registrar_entrega(
    db: AsyncSession,
    *,
    rota: Any,
    pedido: Any,
    operacao: OperacaoTransicaoPedido,
    latitude: Optional[float] = None,
    longitude: Optional[float] = None,
    tempo_voo_s: Optional[float] = None,
) -> None:
    """
    Marca o pedido como entregue e grava a linha correspondente nos KPIs.

    - `tempo_voo_s` é o tempo de voo até a entrega, informado pela simulação: não
      depende da velocidade escolhida nem de pausas. Sem ele, conta-se o tempo
      desde o despacho, corrigido pela aceleração da rota (se for simulada), ou,
      na falta do horário de despacho, o tempo previsto.
    - A distância da rota (com a volta) é dividida igualmente entre os pedidos,
      para que a soma do histórico seja a distância voada.
    """
    despachado_em = pedido.despachado_em
    await PedidoRepository(db).atualizar_status(
        pedido.id,
        StatusPedido.ENTREGUE,
        operacao=operacao,
        rota_id=rota.id,
        drone_id=rota.drone_id,
        latitude=latitude,
        longitude=longitude,
    )

    agora = utc_now()
    tempo_real_min = rota.tempo_min
    momento_entrega = agora
    if despachado_em is not None:
        inicio = ensure_datetime_utc(despachado_em)
        duracao_s = tempo_voo_s
        if duracao_s is None:
            decorrido_s = max(0.0, (agora - inicio).total_seconds())
            duracao_s = decorrido_s * (rota.velocidade_simulacao or 1.0)
        tempo_real_min = round(duracao_s / 60.0, 2)
        momento_entrega = inicio + timedelta(seconds=duracao_s)

    no_prazo = (
        pedido.janela_fim is None
        or momento_entrega <= ensure_datetime_utc(pedido.janela_fim)
    )
    await HistoricoRepository(db).criar(
        pedido_id=pedido.id,
        rota_id=rota.id,
        drone_id=rota.drone_id,
        farmacia_id=pedido.farmacia_id,
        prioridade=pedido.prioridade,
        peso_kg=pedido.peso_kg,
        distancia_km=rota.distancia_km / max(len(rota.pedido_ids or []), 1),
        tempo_real_min=tempo_real_min,
        entregue_no_prazo=no_prazo,
    )


async def concluir_rota(db: AsyncSession, rota_id: int) -> List[int]:
    """
    Encerra a rota e entrega os pedidos que ainda estavam em aberto.

    Pedidos já entregues durante o voo não são registrados de novo. Devolve os
    ids de todos os pedidos entregues na rota.
    """
    rota = await _buscar_rota_aberta(db, rota_id, "concluída")
    pedidos = await PedidoRepository(db).buscar_por_ids(rota.pedido_ids or [])

    for pedido in pedidos:
        if pedido.status not in STATUS_TERMINAIS:
            await registrar_entrega(
                db, rota=rota, pedido=pedido,
                operacao=OperacaoTransicaoPedido.ROTAS_CONCLUIR,
            )

    await RotaRepository(db).atualizar_status(rota_id, "concluida")
    await DroneRepository(db).registrar_missao_concluida(rota.drone_id)
    return [p.id for p in pedidos if p.status == StatusPedido.ENTREGUE]


async def abortar_rota(db: AsyncSession, rota_id: int, motivo: str) -> dict:
    """
    Aborta a rota e devolve à fila os pedidos que não foram entregues.

    O drone só muda de estado se estava voando esta rota: passa a `retornando`.
    Abortar uma rota apenas calculada não interfere no drone.
    """
    rota = await _buscar_rota_aberta(db, rota_id, "abortada")
    em_voo = rota.status == "em_execucao"

    pedido_repo = PedidoRepository(db)
    pedidos = await pedido_repo.buscar_por_ids(rota.pedido_ids or [])
    liberados = [
        p.id for p in pedidos
        if p.status not in STATUS_TERMINAIS and p.status != StatusPedido.PENDENTE
    ]
    if liberados:
        await pedido_repo.atualizar_status_lote(
            ids=liberados,
            status=StatusPedido.PENDENTE,
            operacao=OperacaoTransicaoPedido.ROTAS_ABORTAR,
            drone_id=rota.drone_id,
            observacao=f"Rota {rota_id} abortada: {motivo}",
        )

    await RotaRepository(db).atualizar_status(rota_id, "abortada")
    if em_voo:
        await DroneRepository(db).atualizar(rota.drone_id, status="retornando")

    log.warning("Rota %s abortada. Motivo: %s", rota_id, motivo)
    return {
        "drone_id": rota.drone_id,
        "pedidos_liberados": liberados,
        "drone_retornando": em_voo,
    }


async def cancelar_pedido(db: AsyncSession, pedido: Any) -> dict:
    """
    Cancela o pedido. Se ele já estava em uma rota calculada, a rota é abortada:
    ela voaria até um destino que não existe mais. Os demais pedidos voltam à
    fila para nova roteirização.
    """
    rota_id = pedido.rota_id
    await PedidoRepository(db).atualizar_status(
        pedido.id,
        StatusPedido.CANCELADO,
        operacao=OperacaoTransicaoPedido.API_CANCELAR,
    )
    if rota_id is None:
        return {"rota_abortada": None, "pedidos_liberados": []}

    rota = await RotaRepository(db).buscar_por_id(rota_id)
    if rota is None or rota.status != "calculada":
        return {"rota_abortada": None, "pedidos_liberados": []}

    resultado = await abortar_rota(db, rota_id, f"pedido #{pedido.id} cancelado")
    return {"rota_abortada": rota_id, "pedidos_liberados": resultado["pedidos_liberados"]}
