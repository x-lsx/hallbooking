import hashlib
import hmac
import logging
import secrets
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import BadRequestError, PermissionDeniedError
from app.core.paginations import PaginatedResponse
from app.domains.booking.repository import BookingRepository
from app.domains.moderators.services import RoomModeratorService
from app.domains.rooms.exceptions import RoomNotFound
from app.domains.rooms.models import Room
from app.domains.rooms.repository import RoomRepository
from app.domains.users.models import User

from .constants import (
    PAIRING_CODE_LENGTH,
    PAIRING_GENERATION_ATTEMPTS,
    PAIRING_TTL_SECONDS,
    POLL_INTERVAL_SECONDS,
    SCHEDULE_LIMIT,
)
from .exceptions import (
    DisplayNotFound,
    DisplayPairingInvalid,
    DisplayPairingUnavailable,
    DisplayUnauthorized,
)
from .repository import DisplayRepository
from .schemas import (
    DisplayCreate,
    DisplayEvent,
    DisplayFilter,
    DisplayPairingResponse,
    DisplayResponse,
    DisplayRoom,
    DisplaySchedule,
    DisplayTokenResponse,
)

logger = logging.getLogger(__name__)


def credential_hash(value: str) -> str:
    # SHA-256 подходит для случайных высокоэнтропийных секретов, не для паролей.
    return hashlib.sha256(value.encode()).hexdigest()


def pairing_code_hash(code: str) -> str:
    if len(code) != PAIRING_CODE_LENGTH:
        return credential_hash(code)  # Ранее выданные коды действуют до своего срока.
    # Ключ защищает короткие коды от перебора по одной лишь копии БД.
    key = settings.ACCESS_SECRET_KEY.get_secret_value().encode()
    return hmac.digest(key, f"display-pairing:{code}".encode(), "sha256").hex()


class DisplayService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.repository = DisplayRepository(db)
        self.rooms = RoomRepository(db)
        self.bookings = BookingRepository(db)
        self.moderators = RoomModeratorService(db)

    async def _managed_room(self, actor: User, room_id: int) -> Room:
        if not await self.moderators.can_moderate(actor, room_id):
            raise PermissionDeniedError("Нет прав на этот зал")
        room = await self.rooms.get_by_id(room_id)
        if room is None:
            raise RoomNotFound()
        return room

    async def create_pairing(
        self, actor: User, room_id: int, data: DisplayCreate
    ) -> DisplayPairingResponse:
        room = await self._managed_room(actor, room_id)
        if not room.is_active:
            raise BadRequestError("Зал неактивен")
        expires = datetime.now(timezone.utc) + timedelta(seconds=PAIRING_TTL_SECONDS)
        for _ in range(PAIRING_GENERATION_ATTEMPTS):
            code = str(secrets.randbelow(10**PAIRING_CODE_LENGTH)).zfill(PAIRING_CODE_LENGTH)
            device_id = await self.repository.create_pairing(
                room_id, data.name, pairing_code_hash(code), expires
            )
            if device_id is not None:
                break
        else:
            raise DisplayPairingUnavailable()
        await self.db.commit()
        device = await self.repository.get_by_id(device_id)
        logger.info(
            "display pairing created: device=%s room=%s by=%s",
            device_id,
            room_id,
            actor.id,
        )
        return DisplayPairingResponse(
            device=DisplayResponse.model_validate(device), code=code, expires_at=expires
        )

    async def list_devices(
        self, actor: User, room_id: int, f: DisplayFilter
    ) -> PaginatedResponse[DisplayResponse]:
        await self._managed_room(actor, room_id)
        items, total = await self.repository.list_by_room(room_id, f)
        return PaginatedResponse[DisplayResponse](
            items=[DisplayResponse.model_validate(item) for item in items],
            total=total,
            page=f.page,
            size=f.size,
        )

    async def revoke(
        self, actor: User, room_id: int, device_id: int
    ) -> DisplayResponse:
        await self._managed_room(actor, room_id)
        device = await self.repository.revoke(device_id, room_id)
        if device is None:
            raise DisplayNotFound()
        await self.db.commit()
        logger.info(
            "display revoked: device=%s room=%s by=%s", device_id, room_id, actor.id
        )
        return DisplayResponse.model_validate(device)

    async def activate(self, code: str) -> DisplayTokenResponse:
        token = secrets.token_urlsafe(32)
        device = await self.repository.activate(
            pairing_code_hash(code), credential_hash(token), datetime.now(timezone.utc)
        )
        if device is None:
            raise DisplayPairingInvalid()
        room = await self.rooms.get_by_id(device.room_id)
        if room is None or not room.is_active:
            await self.db.rollback()
            raise DisplayPairingInvalid()
        await self.db.commit()
        logger.info("display activated: device=%s room=%s", device.id, device.room_id)
        return DisplayTokenResponse(
            device=DisplayResponse.model_validate(device), token=token
        )

    async def schedule(self, token: str | None) -> DisplaySchedule:
        if not token or len(token) != 43:
            raise DisplayUnauthorized()
        now = datetime.now(timezone.utc)
        device = await self.repository.authenticate(credential_hash(token), now)
        if device is None:
            raise DisplayUnauthorized()
        room = await self.rooms.get_by_id(device.room_id)
        if room is None:
            raise DisplayUnauthorized()
        zone = ZoneInfo(room.building.timezone)
        day = now.astimezone(zone).date()
        start = datetime.combine(day, time.min, zone).astimezone(timezone.utc)
        end = datetime.combine(day + timedelta(days=1), time.min, zone).astimezone(
            timezone.utc
        )
        bookings = (
            await self.bookings.list_for_display(room.id, start, end, SCHEDULE_LIMIT)
            if room.is_active
            else []
        )
        await self.db.commit()
        return DisplaySchedule(
            server_now=now,
            refresh_after_seconds=POLL_INTERVAL_SECONDS,
            room=DisplayRoom(
                id=room.id,
                number=room.number,
                name=room.name,
                building_number=room.building.number,
                timezone=room.building.timezone,
                is_active=room.is_active,
                open_from=room.open_from,
                open_until=room.open_until,
            ),
            window_start=start,
            window_end=end,
            events=[
                DisplayEvent(
                    title=b.title if b.is_public else "Занято",
                    start_at=b.start_at,
                    end_at=b.end_at,
                )
                for b in bookings
            ],
        )
