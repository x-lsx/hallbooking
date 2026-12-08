"""Интеграционные проверки в отдельной PostgreSQL БД (DISPLAY_TEST_DATABASE_URL)."""
import asyncio
import importlib.util
import os
from pathlib import Path
import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import inspect, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.dependencies import get_current_user
from app.db.postgres import Base, get_db
from app.db.redis import get_redis
from app.domains.booking.models import Booking, BookingStatus
from app.domains.departments.models import Department
from app.domains.displays.constants import ACTIVATION_ATTEMPT_LIMIT
from app.domains.displays.models import DisplayDevice
from app.domains.displays.services import credential_hash, pairing_code_hash
from app.domains.event_format.models import EventFormat
from app.domains.moderators.models import RoomModerator
from app.domains.rooms.models import Building, Room
from app.domains.users.models import User
from app.main import app
from test_regressions import request

URL = os.getenv("DISPLAY_TEST_DATABASE_URL")


@unittest.skipUnless(URL, "Нужна отдельная PostgreSQL: DISPLAY_TEST_DATABASE_URL")
class DisplayIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # У каждого теста собственная схема, существующие таблицы не изменяются.
        self.schema = "display_test_" + uuid4().hex
        self.admin_engine = create_async_engine(URL)
        async with self.admin_engine.begin() as conn:
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS btree_gist"))
            await conn.execute(text(f'CREATE SCHEMA "{self.schema}"'))
        self.engine = create_async_engine(URL, connect_args={"server_settings": {"search_path": f"{self.schema},public"}})
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as conn:
            await conn.run_sync(lambda c: Base.metadata.create_all(c, checkfirst=False))
        self.saved = dict(app.dependency_overrides)
        async def db():
            async with self.sessions() as session:
                yield session
        app.dependency_overrides[get_db] = db
        self.redis = SimpleNamespace(eval=AsyncMock(return_value=1))
        app.dependency_overrides[get_redis] = lambda: self.redis
        self.actor = SimpleNamespace(id=1, is_superuser=False)
        app.dependency_overrides[get_current_user] = lambda: self.actor
        async with self.sessions.begin() as db:
            db.add_all([
                Department(id=1, name="Тест"), EventFormat(id=1, name="Лекция"),
                Building(id=1, number="1", timezone="Asia/Yekaterinburg"),
                User(id=1, email="test@example.test", phone_number="12345", hashed_password="unused"),
                User(id=2, email="other@example.test", phone_number="12345", hashed_password="unused"),
            ])
            await db.flush()
            db.add_all([Room(id=i, building_id=1, number=str(i), capacity=20, type="lecture") for i in (1, 2)])
            await db.flush()
            db.add(RoomModerator(room_id=1, user_id=1, valid_from=datetime.now(UTC) - timedelta(days=1)))

    async def asyncTearDown(self):
        app.dependency_overrides.clear()
        app.dependency_overrides.update(self.saved)
        await self.engine.dispose()
        async with self.admin_engine.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA "{self.schema}" CASCADE'))
        await self.admin_engine.dispose()

    async def pairing(self, room=1):
        status, data, headers = await request(app, "POST", f"/api/rooms/{room}/displays/pairing-code", {"name": "У двери"})
        self.assertEqual(status, 201, data)
        self.assertEqual(headers[b"cache-control"], b"no-store")
        self.assertRegex(data["code"], r"^[0-9]{8}$")
        return data

    async def activated(self):
        pair = await self.pairing()
        status, data, _ = await request(app, "POST", "/api/displays/activate", {"code": pair["code"]})
        self.assertEqual(status, 200, data)
        return pair, data

    async def schedule(self, token):
        return await request(app, "GET", "/api/displays/schedule", headers={"Authorization": f"Bearer {token}"})

    async def test_pair_activate_schedule_revoke_and_no_secret_leak(self):
        pair, activated = await self.activated()
        async with self.sessions() as db:
            device = await db.get(DisplayDevice, pair["device"]["id"])
            self.assertEqual(device.token_hash, credential_hash(activated["token"]))
            self.assertIsNone(device.pairing_hash)
        status, listing, _ = await request(app, "GET", "/api/rooms/1/displays")
        self.assertEqual(status, 200)
        self.assertNotIn("token", str(listing))
        self.assertNotIn("hash", str(listing))
        self.assertNotIn(pair["code"], str(listing))
        status, schedule, _ = await self.schedule(activated["token"])
        self.assertEqual(status, 200, schedule)
        self.assertEqual(schedule["room"]["id"], 1)
        self.assertEqual(schedule["events"], [])
        async with self.sessions() as db:
            self.assertIsNotNone((await db.get(DisplayDevice, pair["device"]["id"])).last_seen_at)
        status, _, _ = await request(app, "POST", f'/api/rooms/1/displays/{pair["device"]["id"]}/revoke')
        self.assertEqual(status, 200)
        self.assertEqual((await self.schedule(activated["token"]))[0], 401)

    async def test_code_is_one_time_even_with_parallel_requests(self):
        pair = await self.pairing()
        async with self.sessions() as db:
            device = await db.get(DisplayDevice, pair["device"]["id"])
            self.assertEqual(device.pairing_hash, pairing_code_hash(pair["code"]))
            self.assertNotEqual(device.pairing_hash, credential_hash(pair["code"]))
        responses = await asyncio.gather(*[
            request(app, "POST", "/api/displays/activate", {"code": pair["code"]}) for _ in range(2)
        ])
        self.assertEqual(sorted(r[0] for r in responses), [200, 401])
        self.assertEqual((await request(app, "POST", "/api/displays/activate", {"code": pair["code"]}))[0], 401)

    async def test_retries_duplicate_code_and_preserves_leading_zeroes(self):
        with patch("app.domains.displays.services.secrets.randbelow", side_effect=[12345, 12345, 6789]):
            first = await self.pairing()
            second = await self.pairing()
        self.assertEqual(first["code"], "00012345")
        self.assertEqual(second["code"], "00006789")
        status, data, _ = await request(app, "POST", "/api/displays/activate", {"code": first["code"]})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["device"]["id"], first["device"]["id"])

    async def test_legacy_pairing_code_can_still_activate(self):
        code = "a" * 32
        pair = await self.pairing()
        async with self.sessions.begin() as db:
            device = await db.get(DisplayDevice, pair["device"]["id"])
            device.pairing_hash = credential_hash(code)
        status, _, _ = await request(app, "POST", "/api/displays/activate", {"code": code})
        self.assertEqual(status, 200)

    async def test_rate_limit_does_not_consume_pairing_code(self):
        pair = await self.pairing()
        self.redis.eval.side_effect = [ACTIVATION_ATTEMPT_LIMIT + 1, 1]
        for expected in (429, 200):
            status, data, _ = await request(app, "POST", "/api/displays/activate", {"code": pair["code"]})
            self.assertEqual(status, expected, data)

    async def test_expired_revoked_and_unknown_codes_fail(self):
        pair = await self.pairing()
        async with self.sessions.begin() as db:
            await db.execute(update(DisplayDevice).values(pairing_expires_at=datetime.now(UTC) - timedelta(seconds=1)))
        self.assertEqual((await request(app, "POST", "/api/displays/activate", {"code": pair["code"]}))[0], 401)
        pair = await self.pairing()
        await request(app, "POST", f'/api/rooms/1/displays/{pair["device"]["id"]}/revoke')
        for code in (pair["code"], "a" * 32, "12345678"):
            self.assertEqual((await request(app, "POST", "/api/displays/activate", {"code": code}))[0], 401)

    async def test_permissions_and_device_scope(self):
        pair, activated = await self.activated()
        for method, path, body in (
            ("POST", "/api/rooms/2/displays/pairing-code", {"name": "Чужой"}),
            ("GET", "/api/rooms/2/displays", None),
            ("POST", f'/api/rooms/2/displays/{pair["device"]["id"]}/revoke', None),
        ):
            self.assertEqual((await request(app, method, path, body))[0], 403)
        self.actor.is_superuser = True
        self.assertEqual((await request(app, "POST", f'/api/rooms/2/displays/{pair["device"]["id"]}/revoke'))[0], 404)
        self.assertEqual((await self.schedule(activated["token"]))[0], 200)
        await self.pairing(room=2)
        app.dependency_overrides.pop(get_current_user)
        # Токен планшета не даёт прав обычного пользователя / модератора.
        self.assertEqual((await request(app, "GET", "/api/rooms/1/displays", headers={"Authorization": f'Bearer {activated["token"]}'}))[0], 401)
        self.assertEqual((await self.schedule(activated["token"]))[0], 200)

    async def test_expired_moderator_cannot_manage_devices(self):
        async with self.sessions.begin() as db:
            await db.execute(update(RoomModerator).values(valid_until=datetime.now(UTC) - timedelta(seconds=1)))
        self.assertEqual((await request(app, "POST", "/api/rooms/1/displays/pairing-code", {"name": "Экран"}))[0], 403)

    async def test_missing_and_unknown_tokens_fail_with_error_contract(self):
        for token in ("", "a" * 43, "jwt.access.token"):
            status, data, _ = await self.schedule(token)
            self.assertEqual(status, 401)
            self.assertEqual(set(data), {"detail"})
        self.assertEqual((await request(app, "GET", "/api/displays/schedule"))[0], 401)

    async def test_feed_filters_room_status_local_day_and_masks_private_data(self):
        _, activated = await self.activated()
        _, empty, _ = await self.schedule(activated["token"])
        start = datetime.fromisoformat(empty["window_start"].replace("Z", "+00:00"))
        self.assertEqual(start.hour, 19)  # Полночь Екатеринбурга в UTC.
        async with self.sessions.begin() as db:
            for i, (room, status, public, offset) in enumerate([
                (1, BookingStatus.APPROVED, True, 8),
                (1, BookingStatus.APPROVED, False, 9),
                (1, BookingStatus.PENDING, True, 10),
                (1, BookingStatus.REJECTED, True, 11),
                (1, BookingStatus.CANCELLED, True, 12),
                (2, BookingStatus.APPROVED, True, 13),
                (1, BookingStatus.APPROVED, True, -1),  # Конец ровно в полночь: исключить.
                (1, BookingStatus.APPROVED, True, 24),  # Начало завтра: исключить.
            ]):
                db.add(Booking(title=f"Название {i}", requester_first_name="Секрет", requester_last_name="Секрет", requester_phone="secret-phone",
                               created_by_id=1, room_id=room, event_id=1, department_id=1,
                               source="online", status=status, attendees_count=5, is_public=public,
                               start_at=start + timedelta(hours=offset), end_at=start + timedelta(hours=offset+1)))
        status, data, _ = await self.schedule(activated["token"])
        self.assertEqual(status, 200)
        self.assertEqual([e["title"] for e in data["events"]], ["Название 0", "Занято"])
        for event in data["events"]:
            self.assertEqual(set(event), {"title", "start_at", "end_at"})
        self.assertNotIn("secret-phone", str(data))
        async with self.sessions.begin() as db:
            await db.execute(update(Booking).where(Booking.title == "Название 0").values(status=BookingStatus.CANCELLED))
        self.assertEqual(len((await self.schedule(activated["token"]))[1]["events"]), 1)

    async def test_inactive_room_hides_events_and_cannot_activate(self):
        _, activated = await self.activated()
        pending = await self.pairing()
        async with self.sessions.begin() as db:
            await db.execute(update(Room).where(Room.id == 1).values(is_active=False))
        status, feed, _ = await self.schedule(activated["token"])
        self.assertEqual(status, 200)
        self.assertFalse(feed["room"]["is_active"])
        self.assertEqual(feed["events"], [])
        self.assertEqual((await request(app, "POST", "/api/displays/activate", {"code": pending["code"]}))[0], 401)
        self.assertEqual((await request(app, "POST", "/api/rooms/1/displays/pairing-code", {"name": "Экран"}))[0], 400)

    async def test_validation_and_pagination(self):
        for name in ("   ", "a" * 129):
            self.assertEqual((await request(app, "POST", "/api/rooms/1/displays/pairing-code", {"name": name}))[0], 422)
        for query in ("size=101", "page=0", "room_id=2"):
            self.assertEqual((await request(app, "GET", f"/api/rooms/1/displays?{query}"))[0], 422)
        await self.pairing()
        await self.pairing()
        status, data, _ = await request(app, "GET", "/api/rooms/1/displays?page=2&size=1")
        self.assertEqual(status, 200)
        self.assertEqual((data["total"], len(data["items"]), data["page"]), (2, 1, 2))

    async def test_display_migration_upgrade_and_downgrade(self):
        path = Path(__file__).resolve().parents[1] / "migrations/versions/c98d41e72ab0_add_display_devices.py"
        spec = importlib.util.spec_from_file_location("display_migration", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        def check(conn):
            DisplayDevice.__table__.drop(conn)
            with Operations.context(MigrationContext.configure(conn)):
                module.upgrade()
                columns = {c["name"] for c in inspect(conn).get_columns("display_devices", schema=self.schema)}
                self.assertEqual(columns, set(DisplayDevice.__table__.columns.keys()))
                module.downgrade()
                self.assertNotIn("display_devices", inspect(conn).get_table_names(schema=self.schema))
                module.upgrade()
        async with self.engine.begin() as conn:
            await conn.run_sync(check)
