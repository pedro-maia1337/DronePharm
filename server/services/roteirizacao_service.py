# =============================================================================
# server/services/roteirizacao_service.py
# Núcleo de roteirização (Clarke-Wright + GA) compartilhado pelo router e pela
# orquestração automática pós-criação de pedido.
# =============================================================================
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any, List, Optional

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from algorithms.algoritmo_genetico import otimizar_rotas
from algorithms.clarke_wright import ClarkeWright
from apis.clima import cliente_clima
from apis.elevacao import cliente_elevacao
from bd.repositories.drone_repo import DroneRepository
from bd.repositories.farmacia_repo import FarmaciaRepository
from bd.repositories.pedido_repo import PedidoRepository
from bd.repositories.rota_repo import RotaRepository
from config.settings import DRONE_ALTITUDE_VOO_M, VENTO_MAX_OPERACIONAL_MS
from domain.pedido_estado import OperacaoTransicaoPedido, StatusPedido
from models.drone import Drone as DroneModel
from models.pedido import Coordenada, Pedido as PedidoModel
from models.rota import Rota as RotaModel
from server.schemas.schemas import (
    PedidoNaoAtendido, RotaResponse, RoteirizarResponse, WaypointResponse,
)
from server.utils.datetime_utils import utc_now

log = logging.getLogger(__name__)

_STATUS_EM_MISSAO = frozenset({"em_voo", "retornando"})


# =============================================================================
# ETAPAS
# =============================================================================

async def _obter_vento_ms(vento_informado: Optional[float], deposito: Coordenada) -> float:
    """
    Vento usado no cálculo: o informado pelo operador ou o do OpenWeatherMap.

    Levanta 422 quando as condições impedem o voo, qualquer que seja a origem.
    """
    if vento_informado is not None:
        if vento_informado > VENTO_MAX_OPERACIONAL_MS:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Vento de {vento_informado:.1f} m/s acima do limite operacional "
                    f"({VENTO_MAX_OPERACIONAL_MS:.0f} m/s)."
                ),
            )
        return vento_informado

    if cliente_clima is None:
        log.warning("Clima não configurado; rota calculada sem considerar o vento.")
        return 0.0

    clima = await asyncio.to_thread(
        cliente_clima.consultar, deposito.latitude, deposito.longitude
    )
    if clima is None:
        log.warning("Clima indisponível; rota calculada sem considerar o vento.")
        return 0.0
    if not clima.operacional:
        raise HTTPException(
            status_code=422,
            detail=f"Condições climáticas impedem o voo. {clima.resumo}",
        )
    return clima.vento_ms


async def _obter_altitude_voo_m(deposito: Coordenada, destinos: List[Coordenada]) -> float:
    try:
        return await asyncio.to_thread(cliente_elevacao.altitude_voo_rota, deposito, destinos)
    except Exception as exc:
        log.warning("Falha ao consultar o relevo (%s); usando altitude padrão.", exc)
        return DRONE_ALTITUDE_VOO_M


def _otimizar(
    drone: DroneModel,
    pedidos: List[PedidoModel],
    vento_ms: float,
    deposito: Coordenada,
    deposito_nome: str,
    altitude_voo_m: float,
    agora: datetime,
) -> List[RotaModel]:
    """Clarke-Wright + GA. Só CPU, sem banco: roda em uma thread separada."""
    cw = ClarkeWright(
        drone, pedidos, vento_ms=vento_ms, deposito=deposito,
        deposito_nome=deposito_nome, altitude_voo_m=altitude_voo_m, agora=agora,
    )
    resultados = otimizar_rotas(
        cw.resolver(), cw.verificador, cw.pedidos_mapa, cw.matriz, vento_ms, agora=agora
    )
    rotas = cw.para_objetos_rota([r.sequencia for r in resultados])
    for rota, resultado in zip(rotas, resultados):
        rota.geracoes_ga = resultado.geracoes
    return rotas


async def _persistir_rota(db: AsyncSession, drone_id: str, rota: RotaModel) -> RotaResponse:
    pedido_ids = [p.id for p in rota.pedidos]
    waypoints = [WaypointResponse(**wp) for wp in rota.para_mavlink()]
    registro = await RotaRepository(db).criar(
        drone_id=drone_id,
        pedido_ids=pedido_ids,
        waypoints=[wp.model_dump() for wp in waypoints],
        metricas={
            "distancia_km": rota.distancia_total_km,
            "tempo_min":    round(rota.tempo_total_min, 2),
            "energia_wh":   rota.energia_wh,
            "carga_kg":     round(rota.carga_total_kg, 3),
            "custo_total":  rota.custo,
        },
        viavel=rota.viavel,
        geracoes_ga=rota.geracoes_ga,
    )
    await PedidoRepository(db).atualizar_status_lote(
        ids=pedido_ids,
        status=StatusPedido.CALCULADO,
        operacao=OperacaoTransicaoPedido.ROTAS_CALCULAR,
        rota_id=registro.id,
        drone_id=drone_id,
    )
    return RotaResponse.de_orm(registro)


# =============================================================================
# PIPELINE
# =============================================================================

async def calcular_rotas_para_pedidos(
    db: AsyncSession,
    *,
    pedido_ids: Optional[List[int]],
    drone_id: str,
    forcar_recalc: bool = False,
    vento_ms: Optional[float] = None,
) -> RoteirizarResponse:
    """
    Calcula e persiste as rotas dos pedidos pendentes para um drone.

    `pedido_ids=None` considera todos os pendentes. Pedidos que o drone não
    consegue atender (peso ou distância) continuam pendentes e são listados em
    `pedidos_nao_atendidos`. Rotas que apenas estouram o prazo de um urgente são
    mantidas com `viavel=False`: entregar atrasado é melhor que não entregar.
    """
    pedido_repo = PedidoRepository(db)
    nao_atendidos: List[PedidoNaoAtendido] = []

    if pedido_ids is None:
        registros = await pedido_repo.listar_pendentes()
    else:
        encontrados = await pedido_repo.buscar_por_ids(pedido_ids)
        registros = [r for r in encontrados if r.status == StatusPedido.PENDENTE]
        nao_atendidos += [
            PedidoNaoAtendido(pedido_id=r.id, motivo=f"Pedido está '{r.status}'.")
            for r in encontrados if r.status != StatusPedido.PENDENTE
        ]
        ausentes = sorted(set(pedido_ids) - {r.id for r in encontrados})
        nao_atendidos += [
            PedidoNaoAtendido(pedido_id=i, motivo="Pedido não encontrado.") for i in ausentes
        ]

    if not registros:
        raise HTTPException(
            status_code=404,
            detail="Nenhum pedido pendente encontrado. Crie pedidos antes de calcular rotas.",
        )

    drone_orm = await DroneRepository(db).buscar_por_id(drone_id)
    _validar_drone_para_calculo(drone_orm, drone_id, forcar_recalc)

    deposito_orm = await FarmaciaRepository(db).buscar_deposito_principal()
    if not deposito_orm:
        raise HTTPException(status_code=404, detail="Nenhum depósito cadastrado no banco.")
    deposito = Coordenada(deposito_orm.latitude, deposito_orm.longitude)

    pedidos = [
        PedidoModel(
            id=r.id,
            coordenada=Coordenada(r.latitude, r.longitude),
            peso_kg=r.peso_kg,
            prioridade=r.prioridade,
            descricao=r.descricao or "",
            horario_pedido=r.criado_em,   # base da janela padrão, se não houver prazo
            janela_fim=r.janela_fim,
        )
        for r in registros
    ]
    drone = DroneModel(
        id=drone_orm.id,
        nome=drone_orm.nome,
        capacidade_max_kg=drone_orm.capacidade_max_kg,
        autonomia_max_km=drone_orm.autonomia_max_km,
        velocidade_ms=drone_orm.velocidade_ms,
        bateria_pct=drone_orm.bateria_pct,
    )

    v_ms = await _obter_vento_ms(vento_ms, deposito)
    altitude_m = await _obter_altitude_voo_m(deposito, [p.coordenada for p in pedidos])
    log.info(
        "Roteirização: %s pedidos | drone %s | vento %.1f m/s | altitude %.0f m",
        len(pedidos), drone.id, v_ms, altitude_m,
    )

    rotas = await asyncio.to_thread(
        _otimizar, drone, pedidos, v_ms, deposito, deposito_orm.nome, altitude_m, utc_now()
    )

    voaveis = [r for r in rotas if r.voavel]
    nao_atendidos += [
        PedidoNaoAtendido(pedido_id=p.id, motivo="; ".join(r.restricoes))
        for r in rotas if not r.voavel for p in r.pedidos
    ]
    if not voaveis:
        raise HTTPException(
            status_code=422,
            detail="O drone não consegue atender os pedidos. " + " ".join(
                f"Pedido #{n.pedido_id}: {n.motivo}." for n in nao_atendidos
            ),
        )

    respostas = [await _persistir_rota(db, drone.id, rota) for rota in voaveis]
    return _montar_resposta(respostas, nao_atendidos, deposito_orm.nome)


def _validar_drone_para_calculo(drone: Any, drone_id: str, forcar_recalc: bool) -> None:
    if not drone:
        raise HTTPException(status_code=404, detail=f"Drone '{drone_id}' não encontrado.")
    if drone.status in _STATUS_EM_MISSAO:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Drone '{drone_id}' está '{drone.status}' e não pode "
                "receber recálculo enquanto houver missão ativa."
            ),
        )
    if drone.status != "aguardando" and not forcar_recalc:
        raise HTTPException(
            status_code=409,
            detail=f"Drone '{drone_id}' está '{drone.status}'. Use forcar_recalc=true para forçar.",
        )


def _montar_resposta(
    rotas: List[RotaResponse],
    nao_atendidos: List[PedidoNaoAtendido],
    deposito_nome: str,
) -> RoteirizarResponse:
    atendidos = sum(len(r.pedido_ids) for r in rotas)
    mensagem = f"{atendidos} pedidos distribuídos em {len(rotas)} voo(s). Depósito: {deposito_nome}."
    if nao_atendidos:
        mensagem += f" {len(nao_atendidos)} pedido(s) não atendido(s)."
    return RoteirizarResponse(
        sucesso=True,
        rotas=rotas,
        total_voos=len(rotas),
        distancia_total_km=sum(r.distancia_km for r in rotas),
        tempo_total_min=sum(r.tempo_min for r in rotas),
        energia_total_wh=sum(r.energia_wh for r in rotas),
        mensagem=mensagem,
        pedidos_nao_atendidos=nao_atendidos,
        calculado_em=utc_now(),
    )
