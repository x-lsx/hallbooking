from app.core.exceptions import AppError, ConflictError, NotFoundError, UnauthorizedError


class DisplayNotFound(NotFoundError):
    detail = "Планшет не найден"


class DisplayUnauthorized(UnauthorizedError):
    detail = "Подключение планшета недействительно. Подключите его заново."


class DisplayPairingInvalid(UnauthorizedError):
    detail = "Код подключения недействителен, уже использован или истёк"


class DisplayPairingUnavailable(ConflictError):
    detail = "Не удалось выдать код подключения. Попробуйте ещё раз."


class DisplayActivationRateLimited(AppError):
    status_code = 429
    code = "too_many_requests"
    detail = "Слишком много попыток подключения. Попробуйте через минуту."
