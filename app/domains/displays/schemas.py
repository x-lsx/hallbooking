from datetime import time

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from .constants import PAIRING_CODE_PATTERN


class DisplayCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=128)


class DisplayActivate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    code: str = Field(pattern=rf"^({PAIRING_CODE_PATTERN}|[a-f0-9]{{32}})$")


class DisplayResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    room_id: int
    name: str
    is_active: bool
    pairing_expires_at: AwareDatetime | None
    last_seen_at: AwareDatetime | None


class DisplayPairingResponse(BaseModel):
    device: DisplayResponse
    code: str = Field(pattern=rf"^{PAIRING_CODE_PATTERN}$")
    expires_at: AwareDatetime


class DisplayTokenResponse(BaseModel):
    device: DisplayResponse
    token: str


class DisplayFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page: int = Field(default=1, ge=1)
    size: int = Field(default=20, ge=1, le=100)

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.size


class DisplayRoom(BaseModel):
    id: int
    number: str
    name: str | None
    building_number: str
    timezone: str
    is_active: bool
    open_from: time
    open_until: time


class DisplayEvent(BaseModel):
    title: str
    start_at: AwareDatetime
    end_at: AwareDatetime


class DisplaySchedule(BaseModel):
    server_now: AwareDatetime
    refresh_after_seconds: int
    room: DisplayRoom
    # Окно — текущие локальные сутки, включая пересекающие полночь события.
    window_start: AwareDatetime
    window_end: AwareDatetime
    events: list[DisplayEvent]
