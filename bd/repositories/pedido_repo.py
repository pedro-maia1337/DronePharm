# =============================================================================
# bd/repositories/pedido_repo.py
# Inclui gravação automática de rastreabilidade a cada mudança de status
# =============================================================================

from datetime import datetime
from typing import List, Optional, Sequence
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from bd.models import Pedido, RastreabilidadePedido
from domain.pedido_estado import (
    OperacaoTransicaoPedido,
    StatusPedido,
    validar_transicao_pedido,
)
from server.websocket.connection_manager import manager
from server.utils.datetime_utils import iso_utc, to_db_datetime, utc_now


class PedidoRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def criar(self, **kwargs) -> Pedido:
        kwargs = self._normalizar_campos_datetime(kwargs)
        pedido = Pedido(**kwargs)
        self.db.add(pedido)
        await self.db.flush()
        await self.db.refresh(pedido)
        # Rastreabilidade: criação
        self._rastrear(pedido.id, "—", "pendente", observacao="Pedido criado")
        await self.db.flush()
        await self._emitir_evento_status(
            pedido.id,
            "pedido_criado",
            status_de=None,
            status_para="pendente",
            rota_id=pedido.rota_id,
        )
        return pedido

    async def buscar_por_id(self, pedido_id: int) -> Optional[Pedido]:
        result = await self.db.execute(select(Pedido).where(Pedido.id == pedido_id))
        return result.scalar_one_or_none()

    async def buscar_por_ids(
        self, ids: Sequence[int], bloquear: bool = False
    ) -> List[Pedido]:
        """
        Pedidos na mesma ordem de `ids` (a ordem de visita, no caso de uma rota).

        `bloquear=True` relê as linhas e as trava até o fim da transação.
        """
        ids = list(dict.fromkeys(ids))
        if not ids:
            return []
        query = select(Pedido).where(Pedido.id.in_(ids))
        if bloquear:
            # Ordem fixa de travamento: evita deadlock entre transações.
            query = query.order_by(Pedido.id).with_for_update().execution_options(
                populate_existing=True
            )
        por_id = {p.id: p for p in (await self.db.execute(query)).scalars().all()}
        return [por_id[i] for i in ids if i in por_id]

    async def listar_pendentes(self) -> List[Pedido]:
        result = await self.db.execute(
            select(Pedido)
            .where(Pedido.status == "pendente")
            .order_by(Pedido.prioridade.asc(), Pedido.criado_em.asc())
        )
        return list(result.scalars().all())

    async def listar(
        self,
        status:      Optional[str] = None,
        statuses:    Optional[Sequence[str]] = None,
        prioridade:  Optional[int] = None,
        farmacia_id: Optional[int] = None,
        limite:      int           = 100,
        offset:      int           = 0,
    ) -> List[Pedido]:
        query = select(Pedido)
        if statuses:
            query = query.where(Pedido.status.in_(tuple(statuses)))
        elif status:
            query = query.where(Pedido.status == status)
        if prioridade:
            query = query.where(Pedido.prioridade == prioridade)
        if farmacia_id:
            query = query.where(Pedido.farmacia_id == farmacia_id)
        query = query.order_by(Pedido.criado_em.desc(), Pedido.id.desc()).offset(offset).limit(limite)
        result = await self.db.execute(query)
        return list(result.scalars().all())

    async def contar(
        self,
        status:      Optional[str] = None,
        statuses:    Optional[Sequence[str]] = None,
        prioridade:  Optional[int] = None,
        farmacia_id: Optional[int] = None,
    ) -> int:
        query = select(func.count()).select_from(Pedido)
        if statuses:
            query = query.where(Pedido.status.in_(tuple(statuses)))
        elif status:
            query = query.where(Pedido.status == status)
        if prioridade:
            query = query.where(Pedido.prioridade == prioridade)
        if farmacia_id:
            query = query.where(Pedido.farmacia_id == farmacia_id)
        result = await self.db.execute(query)
        return int(result.scalar_one() or 0)

    async def atualizar(self, pedido_id: int, **campos) -> Optional[Pedido]:
        campos_validos = {k: v for k, v in campos.items() if v is not None}
        if "status" in campos_validos:
            raise ValueError(
                "O status do pedido não pode ser alterado via atualização genérica; "
                "use os endpoints dedicados ou operações de rota."
            )
        pedido = await self.buscar_por_id(pedido_id)
        if not pedido:
            return None
        if not campos_validos:
            return pedido

        campos_validos = self._normalizar_campos_datetime(campos_validos)
        await self.db.execute(
            update(Pedido).where(Pedido.id == pedido_id).values(**campos_validos)
        )

        return await self.buscar_por_id(pedido_id)

    async def atualizar_status(
        self,
        pedido_id: int,
        status: str,
        operacao: OperacaoTransicaoPedido,
        **contexto,
    ) -> None:
        """Muda o status de um pedido. Ver `atualizar_status_lote`."""
        await self.atualizar_status_lote([pedido_id], status, operacao, **contexto)

    async def atualizar_status_lote(
        self,
        ids:      Sequence[int],
        status:   str,
        operacao: OperacaoTransicaoPedido,
        *,
        rota_id:  Optional[int] = None,
        drone_id: Optional[str] = None,
        estimativa_entrega_em: Optional[datetime] = None,
        latitude:  Optional[float] = None,
        longitude: Optional[float] = None,
        observacao: Optional[str] = None,
    ) -> None:
        """
        Único ponto de mudança de status: valida a transição, grava os horários,
        registra a trilha e notifica os clientes em `/ws/pedidos`.

        É tudo ou nada: se um dos pedidos não puder mudar, nenhum muda.
        `latitude`/`longitude` são a posição do drone no evento, quando conhecida.
        """
        pedidos = await self.buscar_por_ids(ids, bloquear=True)
        for pedido in pedidos:
            validar_transicao_pedido(pedido.status, status, operacao)

        agora = to_db_datetime(utc_now())
        eventos = []
        for pedido in pedidos:
            status_anterior = pedido.status
            rota_evento = rota_id if rota_id is not None else pedido.rota_id

            pedido.status = status
            if rota_id is not None:
                pedido.rota_id = rota_id
            if estimativa_entrega_em is not None:
                pedido.estimativa_entrega_em = to_db_datetime(estimativa_entrega_em)
            if status == StatusPedido.DESPACHADO:
                pedido.despachado_em = agora
            elif status == StatusPedido.ENTREGUE:
                pedido.entregue_em = agora
            elif status == StatusPedido.PENDENTE:
                pedido.rota_id = None
                pedido.despachado_em = None
                pedido.estimativa_entrega_em = None

            self._rastrear(
                pedido.id, status_anterior, status,
                drone_id=drone_id, rota_id=rota_evento,
                latitude=latitude, longitude=longitude, observacao=observacao,
            )
            eventos.append((pedido.id, status_anterior, rota_evento, pedido.estimativa_entrega_em))

        await self.db.flush()

        for pedido_id, status_anterior, rota_evento, estimativa in eventos:
            await self._emitir_evento_status(
                pedido_id,
                f"pedido_{status}",
                status_de=status_anterior,
                status_para=status,
                drone_id=drone_id,
                rota_id=rota_evento,
                estimativa_entrega_em=estimativa,
            )

    async def atualizar_estimativa(self, pedido: Pedido, estimativa: datetime) -> None:
        """Atualiza a previsão de entrega sem gerar evento nem trilha."""
        pedido.estimativa_entrega_em = to_db_datetime(estimativa)
        await self.db.flush()

    @staticmethod
    def _normalizar_campos_datetime(campos: dict) -> dict:
        normalizados = dict(campos)
        for chave in ("janela_fim", "entregue_em", "despachado_em", "estimativa_entrega_em"):
            valor = normalizados.get(chave)
            if isinstance(valor, datetime):
                normalizados[chave] = to_db_datetime(valor)
        return normalizados

    # ── Rastreabilidade interna ───────────────────────────────────────────────

    def _rastrear(
        self,
        pedido_id:   int,
        status_de:   str,
        status_para: str,
        **detalhes,
    ) -> None:
        """
        Acrescenta uma linha à trilha do pedido, na mesma transação da mudança:
        ou as duas são gravadas, ou nenhuma.
        """
        self.db.add(RastreabilidadePedido(
            pedido_id=pedido_id,
            status_de=status_de,
            status_para=status_para,
            **detalhes,
        ))

    async def _emitir_evento_status(
        self,
        pedido_id: int,
        evento: str,
        *,
        status_de: Optional[str],
        status_para: Optional[str],
        drone_id: Optional[str] = None,
        rota_id: Optional[int] = None,
        estimativa_entrega_em: Optional[datetime] = None,
    ) -> None:
        await manager.broadcast_evento_pedido(
            evento,
            {
                "pedido_id": pedido_id,
                "status_de": status_de,
                "status_para": status_para,
                "drone_id": drone_id,
                "rota_id": rota_id,
                "estimativa_entrega_em": iso_utc(estimativa_entrega_em),
                "timestamp": utc_now().isoformat(),
            },
        )
