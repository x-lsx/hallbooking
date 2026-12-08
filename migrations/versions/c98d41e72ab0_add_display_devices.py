"""Привязка планшетов к залам; расписание остаётся в bookings."""
from alembic import op
import sqlalchemy as sa

revision = "c98d41e72ab0"
down_revision = "b27c413f910a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "display_devices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("room_id", sa.Integer(), sa.ForeignKey("rooms.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("token_hash", sa.String(64), unique=True),
        sa.Column("pairing_hash", sa.String(64), unique=True),
        sa.Column("pairing_expires_at", sa.DateTime(timezone=True)),
        sa.Column("last_seen_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("(pairing_hash IS NULL) = (pairing_expires_at IS NULL)", name="ck_display_pairing_expiry"),
        sa.CheckConstraint("NOT is_active OR ((token_hash IS NOT NULL) != (pairing_hash IS NOT NULL))", name="ck_display_active_credential"),
    )
    op.create_index("ix_display_devices_room_id", "display_devices", ["room_id"])


def downgrade() -> None:
    op.drop_table("display_devices")
