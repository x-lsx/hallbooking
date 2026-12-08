from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from .models import DisplayDevice
from .schemas import DisplayFilter


class DisplayRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_pairing(
        self, room_id: int, name: str, pairing_hash: str, expires_at: datetime
    ) -> int | None:
        return await self.db.scalar(
            insert(DisplayDevice)
            .values(room_id=room_id, name=name, pairing_hash=pairing_hash, pairing_expires_at=expires_at)
            .on_conflict_do_nothing(index_elements=[DisplayDevice.pairing_hash])
            .returning(DisplayDevice.id)
        )

    async def get_by_id(self, device_id: int) -> DisplayDevice | None:
        return await self.db.get(DisplayDevice, device_id)

    async def list_by_room(self, room_id: int, f: DisplayFilter) -> tuple[list[DisplayDevice], int]:
        scope = DisplayDevice.room_id == room_id
        total = await self.db.scalar(select(func.count()).select_from(DisplayDevice).where(scope))
        items = await self.db.scalars(
            select(DisplayDevice).where(scope).order_by(DisplayDevice.id.desc())
            .offset(f.offset).limit(f.size)
        )
        return list(items.all()), total or 0

    async def activate(self, pairing_hash: str, token_hash: str, now: datetime) -> DisplayDevice | None:
        # Один UPDATE потребляет код: из конкурентных активаций проходит только одна.
        return await self.db.scalar(
            update(DisplayDevice).where(
                DisplayDevice.pairing_hash == pairing_hash,
                DisplayDevice.pairing_expires_at > now,
                DisplayDevice.is_active.is_(True),
                DisplayDevice.token_hash.is_(None),
            ).values(token_hash=token_hash, pairing_hash=None, pairing_expires_at=None)
            .returning(DisplayDevice)
        )

    async def authenticate(self, token_hash: str, now: datetime) -> DisplayDevice | None:
        return await self.db.scalar(
            update(DisplayDevice).where(
                DisplayDevice.token_hash == token_hash, DisplayDevice.is_active.is_(True),
            ).values(last_seen_at=now).returning(DisplayDevice)
        )

    async def revoke(self, device_id: int, room_id: int) -> DisplayDevice | None:
        return await self.db.scalar(
            update(DisplayDevice).where(DisplayDevice.id == device_id, DisplayDevice.room_id == room_id)
            .values(is_active=False, token_hash=None, pairing_hash=None, pairing_expires_at=None)
            .returning(DisplayDevice)
        )
