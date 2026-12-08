from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.dependencies import CurrentUser
from app.core.error_handlers import ErrorResponse
from app.core.paginations import PaginatedResponse

from .dependencies import DisplayServiceDep, DisplayToken, limit_activation_attempts, prevent_caching
from .schemas import (
    DisplayActivate, DisplayCreate, DisplayFilter, DisplayPairingResponse,
    DisplayResponse, DisplaySchedule, DisplayTokenResponse,
)

router = APIRouter(tags=["Displays"], dependencies=[Depends(prevent_caching)])


@router.post("/rooms/{room_id}/displays/pairing-code", response_model=DisplayPairingResponse, status_code=201)
async def create_pairing(room_id: int, data: DisplayCreate, actor: CurrentUser, service: DisplayServiceDep):
    return await service.create_pairing(actor, room_id, data)


@router.get("/rooms/{room_id}/displays", response_model=PaginatedResponse[DisplayResponse])
async def list_devices(room_id: int, actor: CurrentUser, service: DisplayServiceDep, f: Annotated[DisplayFilter, Query()]):
    return await service.list_devices(actor, room_id, f)


@router.post("/rooms/{room_id}/displays/{device_id}/revoke", response_model=DisplayResponse)
async def revoke(room_id: int, device_id: int, actor: CurrentUser, service: DisplayServiceDep):
    return await service.revoke(actor, room_id, device_id)


@router.post(
    "/displays/activate",
    response_model=DisplayTokenResponse,
    dependencies=[Depends(limit_activation_attempts)],
    responses={429: {"model": ErrorResponse, "description": "Превышен лимит попыток подключения"}},
)
async def activate(data: DisplayActivate, service: DisplayServiceDep):
    return await service.activate(data.code)


@router.get("/displays/schedule", response_model=DisplaySchedule)
async def schedule(token: DisplayToken, service: DisplayServiceDep):
    return await service.schedule(token)
