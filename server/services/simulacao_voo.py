# =============================================================================
# server/services/simulacao_voo.py
# Voo simulado das rotas despachadas, em tarefas asyncio
#
# A trajetória vem de simulation/plano_voo.py; aqui ficam o relógio, o banco e a
# telemetria. Cada quadro usa sua própria transação, de modo que o banco sempre
# reflete o progresso e uma missão interrompida pode ser retomada.
# =============================================================================
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from time import monotonic
from typing import Any, Callable, Coroutine, Dict, List, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from bd.database import AsyncSessionLocal
from bd.repositories.drone_repo import DroneRepository
from bd.repositories.farmacia_repo import FarmaciaRepository
from bd.repositories.pedido_repo import PedidoRepository
from bd.repositories.rota_repo import RotaRepository
from config.settings import (
    DRONE_ALTITUDE_VOO_M, DRONE_TEMPO_POUSO_S,
    SIMULACAO_INTERVALO_S, SIMULACAO_TEMPO_MULTIPLICADOR, SIMULACAO_VOO_HABILITADA,
)
from domain.pedido_estado import STATUS_TERMINAIS, OperacaoTransicaoPedido, StatusPedido
from server.services.missao import concluir_rota, registrar_entrega
from server.services.telemetria_runtime import processar_telemetria
from server.utils.datetime_utils import utc_now
from simulation.plano_voo import EstadoVoo, PlanoVoo, PontoVoo

log = logging.getLogger(__name__)

# "rota:<id>" ou "retorno:<drone>" → tarefa em andamento
_tarefas: Dict[str, asyncio.Task] = {}


# =============================================================================
# CÁLCULOS PUROS
# =============================================================================

def velocidade_para_simular(escolhida: Optional[float] = None) -> Optional[float]:
    """Velocidade a gravar na rota despachada; None quando não há simulação."""
    if not SIMULACAO_VOO_HABILITADA:
        return None
    return escolhida or SIMULACAO_TEMPO_MULTIPLICADOR


def plano_da_rota(rota: Any, drone: Any) -> PlanoVoo:
    """Plano de voo da rota na velocidade de cruzeiro do drone."""
    pontos = [
        PontoVoo(
            float(wp["latitude"]),
            float(wp["longitude"]),
            float(wp.get("altitude") or DRONE_ALTITUDE_VOO_M),
        )
        for wp in (rota.waypoints_json or [])
    ]
    plano = PlanoVoo(pontos, drone.velocidade_ms, DRONE_TEMPO_POUSO_S)
    if plano.num_entregas != len(rota.pedido_ids or []):
        raise ValueError(
            f"Rota {rota.id}: {plano.num_entregas} paradas para "
            f"{len(rota.pedido_ids or [])} pedidos."
        )
    return plano


def payload_simulacao(
    drone_id: str, plano: PlanoVoo, estado: EstadoVoo, tempo_s: float, velocidade: float
) -> dict:
    """
    Progresso da missão no formato consumido pelo painel de monitoramento.

    Os tempos são de relógio real: com a simulação acelerada, é quanto o usuário
    de fato vai esperar.
    """
    restante_s = int(round(max(0.0, plano.duracao_s - tempo_s) / velocidade))
    total_m = plano.distancia_total_m
    agora = utc_now()
    return {
        "timestamp_servidor": agora.isoformat(),
        "status_simulacao": "concluido" if estado.concluido else "executando",
        "drone_id": drone_id,
        "latitude": estado.ponto.latitude,
        "longitude": estado.ponto.longitude,
        "altitude": estado.ponto.altitude_m,
        "velocidade_m_s": estado.velocidade_ms,
        "velocidade_simulacao": velocidade,
        "distancia_percorrida_m": round(estado.distancia_m, 2),
        "distancia_restante_m": round(max(0.0, total_m - estado.distancia_m), 2),
        "progresso_percentual": round(100.0 * estado.distancia_m / total_m, 2) if total_m else 100.0,
        "eta_segundos": restante_s,
        "tempo_restante_segundos": restante_s,
        "horario_estimado_chegada": (agora + timedelta(seconds=restante_s)).isoformat(),
        "tempo_decorrido_segundos": round(min(tempo_s, plano.duracao_s) / velocidade, 2),
        "tempo_total_estimado_segundos": round(plano.duracao_s / velocidade, 2),
    }


# =============================================================================
# EXECUÇÃO
# =============================================================================

async def _emitir_quadro(
    db: AsyncSession,
    drone: Any,
    plano: PlanoVoo,
    tempo_s: float,
    bateria_pct: float,
    status: str,
    velocidade: float,
) -> dict:
    estado = plano.estado(tempo_s)
    extra = payload_simulacao(drone.id, plano, estado, tempo_s, velocidade)
    await processar_telemetria(
        db,
        drone_id=drone.id,
        latitude=estado.ponto.latitude,
        longitude=estado.ponto.longitude,
        altitude_m=estado.ponto.altitude_m,
        velocidade_ms=estado.velocidade_ms,
        bateria_pct=bateria_pct,
        vento_ms=0.0,
        direcao_vento=0.0,
        status=status,
        direcao=estado.direcao_graus,
        extra_payload=extra,
    )
    return extra


async def _voar(
    plano: PlanoVoo,
    tempo_inicial_s: float,
    quadro: Callable[[float], Coroutine[Any, Any, Optional[float]]],
) -> None:
    """
    Avança o relógio da missão até o fim do plano.

    `quadro` devolve a velocidade de simulação vigente, que pode mudar durante o
    voo, ou None para encerrar.
    """
    tempo_s = tempo_inicial_s
    marca = monotonic()
    while True:
        velocidade = await quadro(tempo_s)
        if velocidade is None:
            return
        # Não ultrapassa o fim da missão, para que ela termine na hora prevista.
        falta_s = (plano.duracao_s - tempo_s) / velocidade - (monotonic() - marca)
        await asyncio.sleep(min(SIMULACAO_INTERVALO_S, max(0.0, falta_s)))
        agora = monotonic()
        tempo_s = min(plano.duracao_s, tempo_s + (agora - marca) * velocidade)
        marca = agora


async def _instante_atual(db: AsyncSession, rota: Any, drone: Any, plano: PlanoVoo) -> float:
    """Ponto da missão em que a rota está, pelas entregas feitas e pela posição."""
    pedidos = await PedidoRepository(db).buscar_por_ids(rota.pedido_ids)
    feitas = 0
    for pedido in pedidos:
        if pedido.status not in STATUS_TERMINAIS:
            break
        feitas += 1
    if drone.latitude_atual is None or drone.longitude_atual is None:
        return 0.0
    if feitas == 0 and not any(p.status == StatusPedido.EM_VOO for p in pedidos):
        return 0.0   # recém-despachada: parte do depósito
    return plano.tempo_na_posicao(feitas, drone.latitude_atual, drone.longitude_atual)


async def _simular_rota(rota_id: int) -> None:
    async with AsyncSessionLocal() as db:
        rota = await RotaRepository(db).buscar_por_id(rota_id)
        drone = await DroneRepository(db).buscar_por_id(rota.drone_id)
        plano = plano_da_rota(rota, drone)
        tempo_inicial_s = await _instante_atual(db, rota, drone, plano)
        if rota.velocidade_simulacao is None:   # despachada antes de existir a opção
            await RotaRepository(db).definir_velocidade_simulacao(
                rota_id, SIMULACAO_TEMPO_MULTIPLICADOR)
            await db.commit()

    bateria_inicial = drone.bateria_pct
    distancia_inicial_m = plano.estado(tempo_inicial_s).distancia_m
    autonomia_m = drone.autonomia_max_km * 1000.0
    log.info(
        "Simulação da rota %s: %.0f m em %.0f s, a partir de %.0f s.",
        rota_id, plano.distancia_total_m, plano.duracao_s, tempo_inicial_s,
    )

    async def quadro(tempo_s: float) -> Optional[float]:
        async with AsyncSessionLocal() as db:
            # Trava a rota: concluir ou abortar pela API espera o fim do quadro.
            rota = await RotaRepository(db).buscar_por_id(rota_id, bloquear=True)
            if rota is None or rota.status != "em_execucao":
                log.info("Simulação da rota %s encerrada: rota não está em execução.", rota_id)
                return None
            velocidade = rota.velocidade_simulacao   # relida a cada quadro

            estado = plano.estado(tempo_s)
            pedidos = await PedidoRepository(db).buscar_por_ids(rota.pedido_ids)
            for indice, pedido in enumerate(pedidos[: estado.entregas_feitas]):
                if pedido.status not in STATUS_TERMINAIS:
                    parada = plano.pontos[indice + 1]
                    await registrar_entrega(
                        db, rota=rota, pedido=pedido,
                        operacao=OperacaoTransicaoPedido.ROTAS_CONCLUIR,
                        latitude=parada.latitude, longitude=parada.longitude,
                        tempo_voo_s=plano.instante_entrega(indice),
                    )

            consumo = (estado.distancia_m - distancia_inicial_m) / autonomia_m
            if estado.concluido:
                await concluir_rota(db, rota_id)
            await _emitir_quadro(
                db, drone, plano, tempo_s,
                bateria_pct=max(0.0, bateria_inicial - consumo),
                status="aguardando" if estado.concluido else "em_voo",
                velocidade=velocidade,
            )
            await db.commit()
        return None if estado.concluido else velocidade

    await _voar(plano, tempo_inicial_s, quadro)
    log.info("Simulação da rota %s encerrada.", rota_id)


async def _simular_retorno(drone_id: str) -> None:
    """Voo direto da posição atual ao depósito, após aborto ou retorno manual."""
    async with AsyncSessionLocal() as db:
        drone = await DroneRepository(db).buscar_por_id(drone_id)
        deposito = await FarmaciaRepository(db).buscar_deposito_principal()
        ultimas = await RotaRepository(db).listar_recentes(1, drone_id, status="abortada")

    # A volta mantém a velocidade escolhida para a missão interrompida.
    velocidade = (
        ultimas[0].velocidade_simulacao if ultimas else None
    ) or SIMULACAO_TEMPO_MULTIPLICADOR
    if deposito is None:
        raise RuntimeError("Nenhum depósito ativo para o retorno.")
    destino = PontoVoo(deposito.latitude, deposito.longitude, DRONE_ALTITUDE_VOO_M)
    origem = destino
    if drone.latitude_atual is not None and drone.longitude_atual is not None:
        origem = PontoVoo(drone.latitude_atual, drone.longitude_atual, DRONE_ALTITUDE_VOO_M)

    plano = PlanoVoo([origem, destino], drone.velocidade_ms, 0.0)
    bateria_inicial = drone.bateria_pct
    autonomia_m = drone.autonomia_max_km * 1000.0

    async def quadro(tempo_s: float) -> Optional[float]:
        async with AsyncSessionLocal() as db:
            atual = await DroneRepository(db).buscar_por_id(drone_id, bloquear=True)
            if atual is None or atual.status != "retornando":
                return None
            estado = plano.estado(tempo_s)
            await _emitir_quadro(
                db, drone, plano, tempo_s,
                bateria_pct=max(0.0, bateria_inicial - estado.distancia_m / autonomia_m),
                status="aguardando" if estado.concluido else "retornando",
                velocidade=velocidade,
            )
            await db.commit()
        return None if estado.concluido else velocidade

    await _voar(plano, 0.0, quadro)
    log.info("Drone %s de volta ao depósito.", drone_id)


# =============================================================================
# CONTROLE DAS TAREFAS
# =============================================================================

def _iniciar_tarefa(chave: str, coro: Callable[[], Coroutine[Any, Any, None]]) -> bool:
    if not SIMULACAO_VOO_HABILITADA:
        log.info("Simulação desabilitada; %s aguardará telemetria externa.", chave)
        return False
    atual = _tarefas.get(chave)
    if atual is not None and not atual.done():
        return False

    async def executar() -> None:
        try:
            await coro()
        except asyncio.CancelledError:
            log.info("Simulação %s cancelada.", chave)
            raise
        except Exception:
            log.exception("Falha na simulação %s.", chave)

    tarefa = asyncio.create_task(executar(), name=f"simulacao-{chave}")
    _tarefas[chave] = tarefa
    tarefa.add_done_callback(
        lambda t: _tarefas.pop(chave, None) if _tarefas.get(chave) is t else None
    )
    return True


async def _cancelar_tarefas(chaves: List[str]) -> int:
    """Cancela e espera o término, para que nada mais seja gravado depois."""
    ativas = [t for t in map(_tarefas.get, chaves) if t is not None and not t.done()]
    for tarefa in ativas:
        tarefa.cancel()
    await asyncio.gather(*ativas, return_exceptions=True)
    return len(ativas)


def iniciar_simulacao_rota_em_background(rota_id: int) -> bool:
    """Inicia (ou retoma) o voo simulado de uma rota em execução."""
    return _iniciar_tarefa(f"rota:{rota_id}", lambda: _simular_rota(rota_id))


def iniciar_retorno_em_background(drone_id: str) -> bool:
    """Inicia o voo simulado de volta ao depósito."""
    return _iniciar_tarefa(f"retorno:{drone_id}", lambda: _simular_retorno(drone_id))


async def cancelar_simulacao_rota(rota_id: int) -> bool:
    return await _cancelar_tarefas([f"rota:{rota_id}"]) > 0


async def encerrar_simulacoes() -> None:
    """Para todas as simulações; o banco guarda o necessário para retomá-las."""
    await _cancelar_tarefas(list(_tarefas))


async def retomar_simulacoes() -> int:
    """
    Retoma, na inicialização da API, as missões que estavam em andamento.

    Sem isso, um reinício deixaria rota, drone e pedidos presos "em voo".
    """
    if not SIMULACAO_VOO_HABILITADA:
        return 0
    async with AsyncSessionLocal() as db:
        rotas = await RotaRepository(db).listar_por_status("em_execucao")
        retornando = await DroneRepository(db).listar(status="retornando")
    iniciadas = sum(iniciar_simulacao_rota_em_background(r.id) for r in rotas)
    iniciadas += sum(iniciar_retorno_em_background(d.id) for d in retornando)
    if iniciadas:
        log.info("%s simulação(ões) retomada(s) após reinício.", iniciadas)
    return iniciadas


async def emitir_primeiro_frame_rota(rota_id: int) -> Optional[dict]:
    """Emite o quadro de decolagem e devolve o progresso; None se não for possível."""
    async with AsyncSessionLocal() as db:
        rota = await RotaRepository(db).buscar_por_id(rota_id)
        drone = await DroneRepository(db).buscar_por_id(rota.drone_id)
        payload = await _emitir_quadro(
            db, drone, plano_da_rota(rota, drone), 0.0,
            bateria_pct=drone.bateria_pct, status="em_voo",
            velocidade=rota.velocidade_simulacao or 1.0,
        )
        await db.commit()
        return payload
