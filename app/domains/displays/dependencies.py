from typing import Annotated

from fastapi import Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.asyncio import Redis

from app.db.postgres import dbDep
from app.db.redis import get_redis

from .constants import ACTIVATION_ATTEMPT_LIMIT, ACTIVATION_WINDOW_SECONDS
from .exceptions import DisplayActivationRateLimited
from .services import DisplayService

device_security = HTTPBearer(auto_error=False, scheme_name="DisplayToken")

# Счётчик и срок действия записываются атомарно для всех процессов приложения.
_COUNT_ACTIVATION = """
local attempts = redis.call('INCR', KEYS[1])
if attempts == 1 then
    redis.call('EXPIRE', KEYS[1], ARGV[1])
end
return attempts
"""


async def limit_activation_attempts(
    request: Request, redis: Annotated[Redis, Depends(get_redis)]
) -> None:
    host = request.client.host if request.client else "unknown"
    attempts = await redis.eval(
        _COUNT_ACTIVATION, 1, f"display:activation:{host}", ACTIVATION_WINDOW_SECONDS
    )
    if attempts > ACTIVATION_ATTEMPT_LIMIT:
        raise DisplayActivationRateLimited()


def get_display_service(db: dbDep) -> DisplayService:
    return DisplayService(db)


def get_display_token(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(device_security)]) -> str | None:
    return credentials.credentials if credentials else None


def prevent_caching(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"


DisplayServiceDep = Annotated[DisplayService, Depends(get_display_service)]
DisplayToken = Annotated[str | None, Depends(get_display_token)]
