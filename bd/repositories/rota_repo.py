# =============================================================================
# bd/repositories/rota_repo.py
# =============================================================================

from typing import List, Optional
from sqlalchemy import case, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from bd.models import Rota
from server.utils.datetime_utils import to_db_datetime, utc_now


class RotaRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def criar(
        self,
        drone_id:    str,
        pedido_ids:  List[int],
        waypoints:   list,
        metricas:    dict,
        viavel:      bool,
        geracoes_ga: int = 0,
    ) -> Rota:
        """
        Persiste uma nova rota calculada.

        Parâmetros
        ----------
        geracoes_ga : número de gerações do GA utilizadas na otimização.
                      Exposto na resposta da API para fins de auditoria e
                      análise de desempenho do algoritmo.
        """
        rota = Rota(
            drone_id=drone_id,
            pedido_ids=pedido_ids,
            waypoints_json=waypoints,
            distancia_km=metricas.get("distancia_km", 0.0),
            tempo_min=metricas.get("tempo_min", 0.0),
            energia_wh=metricas.get("energia_wh", 0.0),
            carga_kg=metricas.get("carga_kg", 0.0),
            custo=metricas.get("custo_total", 0.0),
            viavel=viavel,
            geracoes_ga=geracoes_ga,
        )
        self.db.add(rota)
        await self.db.flush()
        await self.db.refresh(rota)
        return rota

    async def buscar_por_id(self, rota_id: int, bloquear: bool = False) -> Optional[Rota]:
        """`bloquear=True` relê a linha e a trava até o fim da transação."""
        query = select(Rota).where(Rota.id == rota_id)
        if bloquear:
            query = query.with_for_update().execution_options(populate_existing=True)
        return (await self.db.execute(query)).scalar_one_or_none()

    async def buscar_ativa_por_drone(self, drone_id: str) -> Optional[Rota]:
        """
        Rota em execução do drone; sem nenhuma, a próxima calculada.

        Os voos de um mesmo cálculo têm o mesmo `criada_em`; o menor id é o
        primeiro planejado.
        """
        result = await self.db.execute(
            select(Rota)
            .where(
                Rota.drone_id == drone_id,
                Rota.status.in_(("calculada", "em_execucao")),
            )
            .order_by(
                case((Rota.status == "em_execucao", 0), else_=1),
                Rota.criada_em.desc(),
                Rota.id,
            )
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def listar_recentes(
        self,
        limite: int = 50,
        drone_id: Optional[str] = None,
        status: Optional[str] = None,
    ) -> List[Rota]:
        query = select(Rota).order_by(Rota.criada_em.desc(), Rota.id.desc())
        if drone_id:
            query = query.where(Rota.drone_id == drone_id)
        if status:
            query = query.where(Rota.status == status)
        result = await self.db.execute(query.limit(limite))
        return list(result.scalars().all())

    async def listar_por_status(self, *status: str) -> List[Rota]:
        result = await self.db.execute(
            select(Rota)
            .where(Rota.status.in_(status))
            .order_by(Rota.criada_em.desc(), Rota.id.desc())
        )
        return list(result.scalars().all())

    async def atualizar_status(self, rota_id: int, status: str) -> None:
        campos: dict = {"status": status}
        if status in ("concluida", "abortada"):
            campos["concluida_em"] = to_db_datetime(utc_now())
        await self.db.execute(update(Rota).where(Rota.id == rota_id).values(**campos))

    async def definir_velocidade_simulacao(self, rota_id: int, velocidade: Optional[float]) -> None:
        await self.db.execute(
            update(Rota).where(Rota.id == rota_id).values(velocidade_simulacao=velocidade)
        )
