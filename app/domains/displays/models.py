from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.mixins import TimestampMixin
from app.db.postgres import Base


class DisplayDevice(Base, TimestampMixin):
    __tablename__ = "display_devices"
    __table_args__ = (
        CheckConstraint(
            "(pairing_hash IS NULL) = (pairing_expires_at IS NULL)",
            name="ck_display_pairing_expiry",
        ),
        CheckConstraint(
            "NOT is_active OR ((token_hash IS NOT NULL) != (pairing_hash IS NOT NULL))",
            name="ck_display_active_credential",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("rooms.id", ondelete="RESTRICT"), index=True)
    name: Mapped[str] = mapped_column(String(128))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    token_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    pairing_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    pairing_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
