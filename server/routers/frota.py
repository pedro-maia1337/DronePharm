# =============================================================================
# server/routers/frota.py
# Gestão de frota e monitoramento de bateria/carga — /api/v1/frota
# =============================================================================

import logging

from fastapi import APIRouter, HTTPException, Query, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from bd.database import get_db
from bd.repositories.drone_repo import DroneRepository
from bd.repositories.telemetria_repo import TelemetriaRepository
from bd.repositories.historico_repo import HistoricoRepository
from bd.repositories.rota_repo import RotaRepository
from config.settings import DRONE_BATERIA_MINIMA, DRONE_CONSUMO_BASE_WH_KM
from server.schemas.schemas import StatusDroneEnum
from server.websocket.connection_manager import manager
from server.security.rest_auth import require_rest_admin
from server.services import missao
from server.services.simulacao_voo import cancelar_simulacao_rota, iniciar_retorno_em_background
from server.utils.datetime_utils import iso_utc

log = logging.getLogger(__name__)
router = APIRouter()


# =============================================================================
# STATUS DA FROTA
# =============================================================================

@router.get(
    "/status",
    summary="Snapshot completo da frota",
    description=(
        "Retorna o estado atual de todos os drones: status, bateria, posição, "
        "missões realizadas e última telemetria recebida."
    ),
)
async def status_frota(db: AsyncSession = Depends(get_db)):
    drone_repo = DroneRepository(db)
    drones     = await drone_repo.listar()

    if not drones:
        return {"resumo": {}, "drones": []}

    ultimas = await TelemetriaRepository(db).buscar_ultimas_por_drones([d.id for d in drones])

    frota = []
    for d in drones:
        ultima = ultimas.get(d.id)
        frota.append({
            "id":                 d.id,
            "nome":               d.nome,
            "status":             d.status,
            "bateria_pct":        round(d.bateria_pct * 100, 1),
            "capacidade_max_kg":  d.capacidade_max_kg,
            "autonomia_max_km":   d.autonomia_max_km,
            "missoes_realizadas": d.missoes_realizadas,
            "latitude_atual":     d.latitude_atual,
            "longitude_atual":    d.longitude_atual,
            "alerta_bateria":     d.bateria_pct <= DRONE_BATERIA_MINIMA,
            "ultima_telem_em":    iso_utc(ultima.criado_em) if ultima else None,
        })

    resumo = {
        "total":          len(drones),
        **{
            s.value: sum(1 for d in drones if d.status == s.value)
            for s in StatusDroneEnum
        },
        "alerta_bateria": sum(1 for d in drones if d.bateria_pct <= DRONE_BATERIA_MINIMA),
    }

    return {"resumo": resumo, "drones": frota}


# =============================================================================
# RANKING DE BATERIA
# =============================================================================

@router.get(
    "/bateria",
    summary="Ranking de bateria da frota",
    description="Lista todos os drones ordenados pelo nível de bateria (maior primeiro).",
)
async def ranking_bateria(db: AsyncSession = Depends(get_db)):
    drone_repo   = DroneRepository(db)
    drones       = await drone_repo.listar()
    drones_sorted = sorted(drones, key=lambda d: d.bateria_pct, reverse=True)

    return {
        "total": len(drones_sorted),
        "drones": [
            {
                "id":                    d.id,
                "nome":                  d.nome,
                "status":                d.status,
                "bateria_pct":           round(d.bateria_pct * 100, 1),
                "autonomia_restante_km": round(d.autonomia_max_km * d.bateria_pct, 2),
                "alerta":                d.bateria_pct <= DRONE_BATERIA_MINIMA,
            }
            for d in drones_sorted
        ],
    }


# =============================================================================
# ALERTA DE BATERIA
# =============================================================================

@router.get(
    "/alerta-bateria",
    summary="Drones com bateria crítica",
    description="Retorna drones com bateria abaixo ou igual ao limiar mínimo operacional.",
)
async def alerta_bateria(
    limiar: float = Query(
        None,
        ge=0.0, le=1.0,
        description="Limiar customizado (0.0–1.0). Padrão: configuração do sistema.",
    ),
    db: AsyncSession = Depends(get_db),
):
    drone_repo = DroneRepository(db)
    telem_repo = TelemetriaRepository(db)
    threshold  = limiar if limiar is not None else DRONE_BATERIA_MINIMA

    drones  = await drone_repo.listar()
    criticos = [d for d in drones if d.bateria_pct <= threshold]

    resultado = []
    ultimas = await telem_repo.buscar_ultimas_por_drones([d.id for d in criticos])
    for d in criticos:
        ultima = ultimas.get(d.id)
        resultado.append({
            "id":          d.id,
            "nome":        d.nome,
            "status":      d.status,
            "bateria_pct": round(d.bateria_pct * 100, 1),
            "latitude":    ultima.latitude  if ultima else d.latitude_atual,
            "longitude":   ultima.longitude if ultima else d.longitude_atual,
            "ultima_telem": iso_utc(ultima.criado_em) if ultima else None,
            "recomendacao": "RETORNO_IMEDIATO" if d.bateria_pct < 0.10 else "RECARREGAR_EM_BREVE",
        })

    return {
        "limiar_pct":     round(threshold * 100, 1),
        "total_criticos": len(resultado),
        "drones":         resultado,
    }


# =============================================================================
# RESUMO DE UM DRONE
# =============================================================================

@router.get(
    "/{drone_id}/resumo",
    summary="Métricas consolidadas de um drone",
    description=(
        "Retorna histórico de missões, consumo estimado, bateria atual "
        "e últimas 5 telemetrias do drone."
    ),
)
async def resumo_drone(drone_id: str, db: AsyncSession = Depends(get_db)):
    drone_repo = DroneRepository(db)
    telem_repo = TelemetriaRepository(db)

    drone = await drone_repo.buscar_por_id(drone_id)
    if not drone:
        raise HTTPException(status_code=404, detail=f"Drone '{drone_id}' não encontrado.")

    ultimas_telem = await telem_repo.historico(drone_id, limite=5)

    totais = await HistoricoRepository(db).totais_por_drone(drone_id)

    return {
        "drone": {
            "id":                drone.id,
            "nome":              drone.nome,
            "status":            drone.status,
            "bateria_pct":       round(drone.bateria_pct * 100, 1),
            "capacidade_max_kg": drone.capacidade_max_kg,
            "autonomia_max_km":  drone.autonomia_max_km,
            "velocidade_ms":     drone.velocidade_ms,
        },
        "historico": {
            "missoes_realizadas":  drone.missoes_realizadas,
            "total_no_historico":  totais["entregas"],
            "distancia_total_km":  round(totais["distancia_km"], 2),
            "consumo_estimado_wh": round(totais["distancia_km"] * DRONE_CONSUMO_BASE_WH_KM, 1),
        },
        "ultimas_telemetrias": [
            {
                "latitude":      t.latitude,
                "longitude":     t.longitude,
                "altitude_m":    t.altitude_m,
                "bateria_pct":   round(t.bateria_pct * 100, 1),
                "velocidade_ms": t.velocidade_ms,
                "vento_ms":      t.vento_ms,
                "status":        t.status,
                "criado_em":     iso_utc(t.criado_em),
            }
            for t in ultimas_telem
        ],
    }


# =============================================================================
# AÇÕES OPERACIONAIS
# =============================================================================

@router.post(
    "/{drone_id}/retornar",
    summary="Acionar retorno de emergência",
    description=(
        "Chama o drone de volta ao depósito. Se ele estiver em missão, a rota é "
        "abortada e os pedidos ainda não entregues voltam à fila."
    ),
)
async def acionar_retorno(
    drone_id: str,
    db: AsyncSession = Depends(get_db),
    _auth=Depends(require_rest_admin),
):
    drone_repo = DroneRepository(db)
    drone = await drone_repo.buscar_por_id(drone_id)
    if not drone:
        raise HTTPException(status_code=404, detail=f"Drone '{drone_id}' não encontrado.")

    rota = await RotaRepository(db).buscar_ativa_por_drone(drone_id)
    em_missao = rota is not None and rota.status == "em_execucao"
    if not em_missao and drone.status not in ("em_voo", "emergencia"):
        raise HTTPException(
            status_code=409,
            detail=f"Drone '{drone_id}' está '{drone.status}' e não está em voo.",
        )

    pedidos_liberados = []
    if em_missao:
        await cancelar_simulacao_rota(rota.id)
        resultado = await missao.abortar_rota(db, rota.id, "retorno de emergência")
        pedidos_liberados = resultado["pedidos_liberados"]
    else:
        await drone_repo.atualizar(drone_id, status="retornando")
    await db.commit()
    iniciar_retorno_em_background(drone_id)

    await manager.broadcast_alerta(
        tipo="RETORNO_ACIONADO",
        drone_id=drone_id,
        detalhe={
            "bateria_pct": drone.bateria_pct,
            "mensagem":    f"Retorno de emergência acionado para {drone.nome}.",
        },
    )
    return {
        "drone_id": drone_id,
        "status":   "retornando",
        "rota_abortada": rota.id if em_missao else None,
        "pedidos_liberados": pedidos_liberados,
        "mensagem": f"Retorno de emergência acionado para {drone.nome}.",
    }


@router.post(
    "/{drone_id}/manutencao",
    summary="Colocar drone em manutenção",
)
async def colocar_em_manutencao(
    drone_id: str,
    motivo: str = Query("Manutenção programada"),
    db: AsyncSession = Depends(get_db),
    _auth=Depends(require_rest_admin),
):
    drone_repo = DroneRepository(db)
    drone = await drone_repo.buscar_por_id(drone_id)
    if not drone:
        raise HTTPException(status_code=404, detail=f"Drone '{drone_id}' não encontrado.")
    if drone.status in ("em_voo", "retornando"):
        raise HTTPException(
            status_code=409,
            detail="Não é possível colocar em manutenção um drone em voo. Acione retorno primeiro.",
        )

    await drone_repo.atualizar(drone_id, status="manutencao")
    log.warning(f"Drone {drone_id} em manutenção. Motivo: {motivo}")
    return {
        "drone_id": drone_id,
        "status":   "manutencao",
        "motivo":   motivo,
        "mensagem": f"{drone.nome} colocado em manutenção.",
    }


@router.post(
    "/{drone_id}/reativar",
    summary="Reativar drone",
    description="Retorna o drone ao status 'aguardando' após manutenção ou recarga.",
)
async def reativar_drone(
    drone_id:    str,
    bateria_pct: float = Query(1.0, ge=0.0, le=1.0, description="Nível de bateria após recarga"),
    db: AsyncSession = Depends(get_db),
    _auth=Depends(require_rest_admin),
):
    drone_repo = DroneRepository(db)
    drone = await drone_repo.buscar_por_id(drone_id)
    if not drone:
        raise HTTPException(status_code=404, detail=f"Drone '{drone_id}' não encontrado.")

    if drone.status == "em_voo":
        raise HTTPException(
            status_code=409,
            detail="Não é possível reativar um drone em voo. Conclua ou aborte a rota primeiro.",
        )

    await drone_repo.atualizar(drone_id, status="aguardando", bateria_pct=bateria_pct)
    log.info(f"Drone {drone_id} reativado. Bateria: {bateria_pct*100:.0f}%")
    return {
        "drone_id":    drone_id,
        "status":      "aguardando",
        "bateria_pct": round(bateria_pct * 100, 1),
        "mensagem":    f"{drone.nome} reativado e disponível para voo.",
    }
