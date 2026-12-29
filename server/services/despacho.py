# =============================================================================
# server/services/despacho.py
# Início de missão: valida drone e rota e coloca os pedidos em voo
# =============================================================================
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from bd.repositories.drone_repo import DroneRepository
from bd.repositories.pedido_repo import PedidoRepository
from bd.repositories.rota_repo import RotaRepository
from domain.pedido_estado import OperacaoTransicaoPedido, StatusPedido
from server.services.simulacao_voo import (
    emitir_primeiro_frame_rota,
    iniciar_simulacao_rota_em_background,
    velocidade_para_simular,
)


def _conflito(detalhe: str) -> HTTPException:
    return HTTPException(status_code=409, detail=detalhe)


def _validar_drone(drone: Any, rota: Any) -> None:
    """A bateria pode ter mudado desde o cálculo da rota; confere de novo."""
    if drone.status != "aguardando":
        raise _conflito(
            f"Drone '{drone.id}' está '{drone.status}' e não pode iniciar a rota {rota.id}."
        )
    if rota.carga_kg > drone.capacidade_max_kg + 1e-9:
        raise _conflito(
            f"A carga da rota {rota.id} ({rota.carga_kg:.2f} kg) excede a capacidade "
            f"do drone '{drone.id}' ({drone.capacidade_max_kg:.2f} kg)."
        )
    alcance_km = drone.autonomia_max_km * drone.bateria_pct
    if rota.distancia_km > alcance_km + 1e-6:
        raise _conflito(
            f"Bateria insuficiente: o drone '{drone.id}' alcança {alcance_km:.1f} km com "
            f"{drone.bateria_pct * 100:.0f}% de carga, e a rota {rota.id} tem "
            f"{rota.distancia_km:.1f} km. Recarregue o drone antes de despachar."
        )


async def despachar_rota(
    db: AsyncSession, rota_id: int, velocidade_simulacao: Optional[float] = None
) -> Dict[str, Any]:
    """
    Inicia a execução física de uma rota calculada. Não faz commit.

    `velocidade_simulacao` acelera o voo simulado; omitida, vale o padrão.

    Rota e drone ficam travados até o fim da transação: duas requisições
    simultâneas não conseguem despachar a mesma rota nem o mesmo drone.
    """
    rota_repo   = RotaRepository(db)
    pedido_repo = PedidoRepository(db)
    drone_repo  = DroneRepository(db)

    rota = await rota_repo.buscar_por_id(rota_id, bloquear=True)
    if not rota:
        raise HTTPException(status_code=404, detail=f"Rota {rota_id} não encontrada.")
    if rota.status != "calculada":
        raise _conflito(f"Rota {rota_id} não pode ser despachada com status '{rota.status}'.")

    pedido_ids = rota.pedido_ids or []
    if not pedido_ids:
        raise _conflito(f"Rota {rota_id} não possui pedidos associados para despacho.")

    drone = await drone_repo.buscar_por_id(rota.drone_id, bloquear=True)
    if not drone:
        raise _conflito(f"Drone '{rota.drone_id}' da rota {rota_id} não está cadastrado.")
    _validar_drone(drone, rota)
    ativa = await rota_repo.buscar_ativa_por_drone(rota.drone_id)
    if ativa is not None and ativa.status == "em_execucao":
        raise _conflito(f"Drone '{drone.id}' ainda está executando a rota {ativa.id}.")

    pedidos = await pedido_repo.buscar_por_ids(pedido_ids)
    indisponiveis = sorted(
        set(pedido_ids)
        - {p.id for p in pedidos if p.status == StatusPedido.CALCULADO and p.rota_id == rota_id}
    )
    if indisponiveis:
        raise _conflito(
            f"Pedidos {indisponiveis} não estão mais disponíveis na rota {rota_id}. "
            "Aborte a rota e calcule novamente."
        )

    velocidade = velocidade_para_simular(velocidade_simulacao)
    await rota_repo.definir_velocidade_simulacao(rota_id, velocidade)
    await rota_repo.atualizar_status(rota_id, "em_execucao")
    await pedido_repo.atualizar_status_lote(
        ids=pedido_ids,
        status=StatusPedido.DESPACHADO,
        operacao=OperacaoTransicaoPedido.ROTAS_DESPACHAR,
        rota_id=rota_id,
        drone_id=rota.drone_id,
    )
    await drone_repo.atualizar(rota.drone_id, status="em_voo")

    return {
        "mensagem": f"Rota {rota_id} despachada com sucesso.",
        "rota_id": rota_id,
        "drone_id": rota.drone_id,
        "status_rota": "em_execucao",
        "status_pedidos": StatusPedido.DESPACHADO,
        "pedidos_despachados": pedido_ids,
        "velocidade_simulacao": velocidade,
    }


async def forcar_inicio_voo(
    db: AsyncSession, rota_id: int, velocidade_simulacao: Optional[float] = None
) -> Dict[str, Any]:
    """Despacha e emite o primeiro quadro de telemetria antes de responder."""
    resultado = await despachar_rota(db, rota_id, velocidade_simulacao)
    await db.commit()

    payload = await emitir_primeiro_frame_rota(rota_id)
    simulacao_iniciada = iniciar_simulacao_rota_em_background(rota_id)

    resultado.update(payload or {})
    resultado.update(
        {
            "mensagem": f"Rota {rota_id} iniciou simulacao imediata.",
            "simulacao_iniciada": simulacao_iniciada,
            "primeiro_frame_emitido": payload is not None,
        }
    )
    return resultado
