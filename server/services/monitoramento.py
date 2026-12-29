# =============================================================================
# server/services/monitoramento.py
# Snapshot das missões em andamento, para a carga inicial do mapa
# =============================================================================
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from bd.repositories.drone_repo import DroneRepository
from bd.repositories.pedido_repo import PedidoRepository
from bd.repositories.rota_repo import RotaRepository
from bd.repositories.telemetria_repo import TelemetriaRepository
from domain.pedido_estado import StatusPedido
from server.services.eta import eta_direto_s

STATUS_PEDIDOS_MONITORAMENTO: Sequence[str] = (
    StatusPedido.DESPACHADO,
    StatusPedido.EM_VOO,
)


def montar_payload_monitoramento(
    *,
    drone_id: str,
    pedido_id: Optional[int],
    latitude: Optional[float],
    longitude: Optional[float],
    velocidade_ms: Optional[float],
    direcao: Optional[float],
    status_missao: Optional[str],
    eta_segundos: Optional[int],
) -> Dict[str, Any]:
    return {
        "drone_id": drone_id,
        "pedido_id": pedido_id,
        "posicao": {
            "lat": latitude,
            "lng": longitude,
        },
        "vetor": {
            "velocidade_ms": velocidade_ms,
            "direcao": direcao,
        },
        "status_missao": status_missao,
        "eta_segundos": eta_segundos,
    }


def _pedido_principal_na_rota(
    rota: Any,
    pedidos_por_id: Dict[int, Any],
) -> Optional[Any]:
    for status in (StatusPedido.EM_VOO, StatusPedido.DESPACHADO):
        for pedido_id in rota.pedido_ids or []:
            pedido = pedidos_por_id.get(pedido_id)
            if pedido and pedido.status == status:
                return pedido
    return None


async def listar_snapshot_monitoramento(db: AsyncSession) -> List[Dict[str, Any]]:
    rota_repo = RotaRepository(db)
    pedido_repo = PedidoRepository(db)
    drone_repo = DroneRepository(db)
    telemetria_repo = TelemetriaRepository(db)

    rotas_ativas = await rota_repo.listar_por_status("em_execucao")
    if not rotas_ativas:
        return []

    pedido_ids = [
        pedido_id
        for rota in rotas_ativas
        for pedido_id in (rota.pedido_ids or [])
    ]
    if not pedido_ids:
        return []

    pedidos = await pedido_repo.buscar_por_ids(pedido_ids)
    pedidos_por_id = {
        pedido.id: pedido
        for pedido in pedidos
        if pedido.status in STATUS_PEDIDOS_MONITORAMENTO
    }
    if not pedidos_por_id:
        return []

    drone_ids = [rota.drone_id for rota in rotas_ativas]
    drones = {
        drone.id: drone
        for drone in await drone_repo.buscar_por_ids(drone_ids)
    }
    telemetrias = await telemetria_repo.buscar_ultimas_por_drones(drone_ids)

    snapshot: List[Dict[str, Any]] = []
    for rota in rotas_ativas:
        pedido = _pedido_principal_na_rota(rota, pedidos_por_id)
        if pedido is None:
            continue

        drone = drones.get(rota.drone_id)
        telemetria = telemetrias.get(rota.drone_id)

        latitude = (
            telemetria.latitude if telemetria is not None
            else getattr(drone, "latitude_atual", None)
        )
        longitude = (
            telemetria.longitude if telemetria is not None
            else getattr(drone, "longitude_atual", None)
        )
        velocidade_ms = (
            telemetria.velocidade_ms if telemetria is not None
            else getattr(drone, "velocidade_ms", None)
        )
        direcao = telemetria.direcao if telemetria is not None else None

        snapshot.append(
            montar_payload_monitoramento(
                drone_id=rota.drone_id,
                pedido_id=pedido.id,
                latitude=latitude,
                longitude=longitude,
                velocidade_ms=velocidade_ms,
                direcao=direcao,
                status_missao=pedido.status,
                eta_segundos=eta_direto_s(
                    latitude, longitude, pedido.latitude, pedido.longitude, velocidade_ms
                ),
            )
        )

    return snapshot
