# =============================================================================
# bd/repositories/drone_repo.py
# =============================================================================

from typing import List, Optional, Sequence

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from bd.models import Drone


class DroneRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def criar(self, **kwargs) -> Drone:
        drone = Drone(**kwargs)
        self.db.add(drone)
        await self.db.flush()
        await self.db.refresh(drone)
        return drone

    async def buscar_por_id(self, drone_id: str, bloquear: bool = False) -> Optional[Drone]:
        """`bloquear=True` relê a linha e a trava até o fim da transação."""
        query = select(Drone).where(Drone.id == drone_id)
        if bloquear:
            query = query.with_for_update().execution_options(populate_existing=True)
        return (await self.db.execute(query)).scalar_one_or_none()

    async def buscar_por_ids(self, drone_ids: Sequence[str]) -> List[Drone]:
        ids = list(dict.fromkeys(drone_ids))
        if not ids:
            return []
        result = await self.db.execute(
            select(Drone).where(Drone.id.in_(ids)).order_by(Drone.id)
        )
        return list(result.scalars().all())

    async def listar(self, status: Optional[str] = None) -> List[Drone]:
        query = select(Drone).order_by(Drone.id)
        if status:
            query = query.where(Drone.status == status)
        return list((await self.db.execute(query)).scalars().all())

    async def buscar_disponiveis(self) -> List[Drone]:
        """Drones com status 'aguardando', da maior para a menor bateria."""
        result = await self.db.execute(
            select(Drone)
            .where(Drone.status == "aguardando")
            .order_by(Drone.bateria_pct.desc(), Drone.id)
        )
        return list(result.scalars().all())

    async def atualizar(self, drone_id: str, **campos) -> Optional[Drone]:
        """Atualiza os campos informados; valores None são ignorados."""
        campos_validos = {k: v for k, v in campos.items() if v is not None}
        if campos_validos:
            await self.db.execute(
                update(Drone).where(Drone.id == drone_id).values(**campos_validos)
            )
        return await self.buscar_por_id(drone_id)

    async def registrar_missao_concluida(self, drone_id: str) -> None:
        """Soma uma missão e devolve o drone à fila de disponíveis."""
        await self.db.execute(
            update(Drone)
            .where(Drone.id == drone_id)
            .values(
                missoes_realizadas=Drone.missoes_realizadas + 1,
                status="aguardando",
            )
        )
