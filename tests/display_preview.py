"""Локальная UI-проверка на временной БД display_test; не запускать в production."""
import asyncio
import sys
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select
from sqlalchemy.engine import make_url
import uvicorn

from app.core.config import settings
from app.core.security import hashed_password
from app.db.postgres import AsyncSessionLocal, engine
from app.db.models import Building, Room, User, Department, EventFormat, Booking, RoomFormat
from app.main import app


async def seed() -> None:
    url = make_url(settings.POSTGRES_URL)
    if (url.host, url.port, url.database) != ("127.0.0.1", 15439, "display_test"):
        raise RuntimeError("Разрешена только временная БД display_test на порту 15439")
    async with AsyncSessionLocal.begin() as db:
        if await db.scalar(select(User).where(User.email == "display@example.com")):
            return
        user = User(email="display@example.com", phone_number="+79990000000", first_name="Тест", last_name="Афиши", hashed_password=hashed_password("DisplayTest123!"), is_superuser=True, is_verified=True)
        building = Building(number="1", timezone="Asia/Yekaterinburg")
        department = Department(name="Тестовое подразделение")
        event_format = EventFormat(name="Встреча")
        db.add_all([user, building, department, event_format])
        await db.flush()
        room = Room(building_id=building.id, number="145", name="Лекторий · тестовые данные", capacity=100, type="Лекторий", open_from=time(0), open_until=time(23, 59))
        db.add(room)
        await db.flush()
        db.add(RoomFormat(room_id=room.id, event_format_id=event_format.id))
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        for title, minutes, public in [("Встреча студенческого совета", -90, True), ("Название закрытой встречи", -30, False), ("Лекция: дизайн будущего", 30, True), ("Клуб проектных команд", 90, True)]:
            db.add(Booking(title=title, requester_first_name="Тест", requester_last_name="Гость", requester_phone="+79990000001", created_by_id=user.id, room_id=room.id, event_id=event_format.id, department_id=department.id, source="offline", status="approved", attendees_count=10, is_public=public, start_at=now+timedelta(minutes=minutes), end_at=now+timedelta(minutes=minutes+60)))
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed())
    uvicorn.run(app, host="127.0.0.1", port=8014)
