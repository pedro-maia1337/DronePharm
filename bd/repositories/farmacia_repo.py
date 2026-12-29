# =============================================================================
# bd/repositories/farmacia_repo.py
# =============================================================================

from typing import List, Optional
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from bd.models import Farmacia


class FarmaciaRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def criar(self, **kwargs) -> Farmacia:
        farmacia = Farmacia(**kwargs)
        self.db.add(farmacia)
        await self.db.flush()
        await self.db.refresh(farmacia)
        return farmacia

    async def buscar_por_id(self, farmacia_id: int) -> Optional[Farmacia]:
        result = await self.db.execute(
            select(Farmacia).where(Farmacia.id == farmacia_id)
        )
        return result.scalar_one_or_none()

    async def buscar_por_cnpj(self, cnpj: str) -> Optional[Farmacia]:
        result = await self.db.execute(
            select(Farmacia).where(Farmacia.cnpj == cnpj)
        )
        return result.scalar_one_or_none()

    async def listar(
        self, deposito: Optional[bool] = None, so_ativas: bool = True
    ) -> List[Farmacia]:
        query = select(Farmacia)
        if so_ativas:
            query = query.where(Farmacia.ativa.is_(True))
        if deposito is not None:
            query = query.where(Farmacia.deposito == deposito)
        result = await self.db.execute(query.order_by(Farmacia.nome))
        return list(result.scalars().all())

    async def buscar_deposito_principal(self) -> Optional[Farmacia]:
        """Farmácia-polo ativa; havendo mais de uma, a de menor id."""
        result = await self.db.execute(
            select(Farmacia)
            .where(Farmacia.deposito.is_(True), Farmacia.ativa.is_(True))
            .order_by(Farmacia.id)
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def atualizar(self, farmacia_id: int, **campos) -> Optional[Farmacia]:
        campos_validos = {k: v for k, v in campos.items() if v is not None}
        if not campos_validos:
            return await self.buscar_por_id(farmacia_id)
        await self.db.execute(
            update(Farmacia).where(Farmacia.id == farmacia_id).values(**campos_validos)
        )
        return await self.buscar_por_id(farmacia_id)

    async def desativar(self, farmacia_id: int):
        await self.db.execute(
            update(Farmacia).where(Farmacia.id == farmacia_id).values(ativa=False)
        )
