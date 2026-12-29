# =============================================================================
# server/routers/rotas.py
# Roteirização e gestão de rotas — /api/v1/rotas
# =============================================================================

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from bd.database import get_db
from bd.repositories.rota_repo import RotaRepository
from server.schemas.schemas import (
    RotaAbortarRequest, RotaDespacharRequest, RotaListResponse, RotaResponse,
    RoteirizarRequest, RoteirizarResponse, VelocidadeSimulacaoRequest,
)
from server.security.rest_auth import require_rest_admin, require_rest_write
from server.services import missao
from server.services.despacho import despachar_rota, forcar_inicio_voo
from server.services.roteirizacao_service import calcular_rotas_para_pedidos
from server.services.simulacao_voo import (
    cancelar_simulacao_rota,
    iniciar_retorno_em_background,
    iniciar_simulacao_rota_em_background,
)

log = logging.getLogger(__name__)

router = APIRouter()


# =============================================================================
# CALCULAR ROTAS
# =============================================================================

@router.post(
    "/calcular",
    response_model=RoteirizarResponse,
    summary="Calcular rotas otimizadas (Clarke-Wright + GA)",
    description=(
        "Executa o pipeline completo de roteirização: "
        "Clarke-Wright Savings (fase 1) → Algoritmo Genético (fase 2). "
        "Persiste as rotas no banco e atualiza o status dos pedidos para `calculado`. "
        "Consulta automaticamente OpenWeatherMap para dados de vento."
    ),
)
async def calcular_rotas(
    body: RoteirizarRequest,
    db:   AsyncSession = Depends(get_db),
    _auth=Depends(require_rest_write),
):
    return await calcular_rotas_para_pedidos(
        db,
        pedido_ids=body.pedido_ids,
        drone_id=body.drone_id,
        forcar_recalc=body.forcar_recalc,
        vento_ms=body.vento_ms,
    )


# =============================================================================
# HISTÓRICO
# =============================================================================

@router.get(
    "/historico",
    response_model=RotaListResponse,
    summary="Histórico de rotas",
    description="Retorna as rotas mais recentes. Filtre por drone com `drone_id`.",
)
async def listar_historico(
    limite:   int           = Query(50, ge=1, le=500),
    drone_id: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    rota_repo = RotaRepository(db)
    rotas     = await rota_repo.listar_recentes(limite=limite, drone_id=drone_id)
    return {"total": len(rotas), "rotas": [RotaResponse.de_orm(r) for r in rotas]}


@router.get(
    "/em-execucao",
    response_model=RotaListResponse,
    summary="Rotas atualmente em execução",
)
async def rotas_em_execucao(db: AsyncSession = Depends(get_db)):
    rota_repo = RotaRepository(db)
    rotas     = await rota_repo.listar_por_status("em_execucao")
    return {"total": len(rotas), "rotas": [RotaResponse.de_orm(r) for r in rotas]}


# =============================================================================
# ROTA POR ID
# =============================================================================

@router.get(
    "/{rota_id}",
    response_model=RotaResponse,
    summary="Buscar rota por ID",
)
async def buscar_rota(rota_id: int, db: AsyncSession = Depends(get_db)):
    rota_repo = RotaRepository(db)
    rota      = await rota_repo.buscar_por_id(rota_id)
    if not rota:
        raise HTTPException(status_code=404, detail=f"Rota {rota_id} não encontrada.")
    return RotaResponse.de_orm(rota)


# =============================================================================
# DESPACHAR ROTA
# =============================================================================

@router.post(
    "/{rota_id}/despachar",
    summary="Despachar rota e iniciar missão",
    description=(
        "Marca a rota como em execução e promove todos os pedidos da rota "
        "para o estado de despacho no início físico da missão."
    ),
)
async def iniciar_rota(
    rota_id: int,
    body: Optional[RotaDespacharRequest] = None,
    db: AsyncSession = Depends(get_db),
    _auth=Depends(require_rest_write),
):
    resultado = await despachar_rota(
        db, rota_id, body.velocidade_simulacao if body else None
    )
    await db.commit()
    resultado["simulacao_iniciada"] = iniciar_simulacao_rota_em_background(rota_id)
    return resultado


@router.post(
    "/{rota_id}/simular-agora",
    summary="Forcar inicio imediato da simulacao",
    description=(
        "Despacha a rota, emite o primeiro frame de telemetria imediatamente "
        "e inicia a simulacao em background sem aguardar polling."
    ),
)
async def simular_agora(
    rota_id: int,
    body: Optional[RotaDespacharRequest] = None,
    db: AsyncSession = Depends(get_db),
    _auth=Depends(require_rest_write),
):
    return await forcar_inicio_voo(
        db, rota_id, body.velocidade_simulacao if body else None
    )


@router.patch(
    "/{rota_id}/velocidade-simulacao",
    response_model=RotaResponse,
    summary="Mudar a velocidade da simulação em andamento",
    description=(
        "Vale a partir do próximo quadro de telemetria. Não altera a velocidade "
        "do drone nem os tempos gravados no histórico."
    ),
)
async def mudar_velocidade_simulacao(
    rota_id: int,
    body: VelocidadeSimulacaoRequest,
    db: AsyncSession = Depends(get_db),
    _auth=Depends(require_rest_write),
):
    rota_repo = RotaRepository(db)
    rota = await rota_repo.buscar_por_id(rota_id, bloquear=True)
    if not rota:
        raise HTTPException(status_code=404, detail=f"Rota {rota_id} não encontrada.")
    if rota.status != "em_execucao" or rota.velocidade_simulacao is None:
        raise HTTPException(
            status_code=409, detail=f"A rota {rota_id} não tem simulação em andamento."
        )
    await rota_repo.definir_velocidade_simulacao(rota_id, body.velocidade_simulacao)
    await db.commit()
    return RotaResponse.de_orm(await rota_repo.buscar_por_id(rota_id))


# =============================================================================
# CONCLUIR ROTA
# =============================================================================

@router.patch(
    "/{rota_id}/concluir",
    summary="Marcar rota como concluída",
    description=(
        "Finaliza a rota, marca todos os pedidos como entregues "
        "e registra o histórico de entregas para KPIs."
    ),
)
async def concluir_rota(
    rota_id: int,
    db: AsyncSession = Depends(get_db),
    _auth=Depends(require_rest_write),
):
    # Para a simulação antes de travar a rota: nada mais é gravado em paralelo.
    await cancelar_simulacao_rota(rota_id)
    entregues = await missao.concluir_rota(db, rota_id)
    return {
        "mensagem": f"Rota {rota_id} concluída. {len(entregues)} entrega(s) registrada(s).",
        "rota_id": rota_id,
        "pedidos_entregues": entregues,
    }


# =============================================================================
# ABORTAR ROTA
# =============================================================================

@router.patch(
    "/{rota_id}/abortar",
    summary="Abortar rota em execução",
    description=(
        "Cancela a rota e devolve à fila os pedidos ainda não entregues. "
        "Se a rota estava em voo, o drone retorna ao depósito."
    ),
)
async def abortar_rota(
    rota_id: int,
    body: RotaAbortarRequest = RotaAbortarRequest(),
    db: AsyncSession = Depends(get_db),
    _auth=Depends(require_rest_admin),
):
    simulacao_cancelada = await cancelar_simulacao_rota(rota_id)
    motivo = body.motivo or "Não informado"
    resultado = await missao.abortar_rota(db, rota_id, motivo)
    await db.commit()
    if resultado["drone_retornando"]:
        iniciar_retorno_em_background(resultado["drone_id"])

    return {
        "mensagem": f"Rota {rota_id} abortada. Pedidos devolvidos à fila.",
        "rota_id": rota_id,
        "pedidos_liberados": resultado["pedidos_liberados"],
        "drone_retornando": resultado["drone_retornando"],
        "motivo": motivo,
        "simulacao_cancelada": simulacao_cancelada,
    }
