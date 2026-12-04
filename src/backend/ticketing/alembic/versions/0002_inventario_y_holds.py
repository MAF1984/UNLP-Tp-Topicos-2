"""Inventario y holds (D4): secciones, asientos, zonas, holds y sus líneas, con la copia del precio.

`hold.currency`, `seat_allocation.unit_price_minor` y `zone_hold.unit_price_minor` son la copia del precio
tomada al crear el hold; admiten NULL a nivel de base porque los INSERT a mano de los tests no las informan
(el repositorio siempre las escribe). Los instantes los provee el puerto Clock: ningún DEFAULT usa now().

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-23
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATEMENTS = [
    """CREATE TABLE inventory_section (
        section_id  uuid PRIMARY KEY,
        event_id    uuid NOT NULL,
        type        text NOT NULL CHECK (type IN ('NUMBERED', 'GENERAL')),
        price_minor bigint NOT NULL CHECK (price_minor >= 0),
        currency    char(3) NOT NULL
    )""",
    "CREATE INDEX ix_inventory_section_event ON inventory_section (event_id)",
    """CREATE TABLE seat (
        seat_id    uuid PRIMARY KEY,
        section_id uuid NOT NULL REFERENCES inventory_section (section_id),
        row        text NOT NULL,
        number     integer NOT NULL
    )""",
    "CREATE INDEX ix_seat_section ON seat (section_id)",
    # zone_id = section_id de la sección GENERAL (el section_id del payload de zonas es el zone_id, D4)
    """CREATE TABLE zone_inventory (
        zone_id   uuid PRIMARY KEY,
        capacity  integer NOT NULL CHECK (capacity >= 0),
        available integer NOT NULL,
        CONSTRAINT ck_zone_available CHECK (available >= 0 AND available <= capacity)
    )""",
    """CREATE TABLE hold (
        hold_id         uuid PRIMARY KEY,
        user_id         uuid NOT NULL,
        event_id        uuid NOT NULL,
        status          text NOT NULL CHECK (status IN ('HELD', 'SOLD', 'EXPIRED', 'RELEASED')),
        held_until      timestamptz NOT NULL,
        extension_count integer NOT NULL DEFAULT 0 CHECK (extension_count IN (0, 1)),
        version         integer NOT NULL DEFAULT 1,
        currency        char(3)
    )""",
    "CREATE INDEX ix_hold_due ON hold (held_until) WHERE status = 'HELD'",
    """CREATE TABLE seat_allocation (
        hold_id          uuid NOT NULL REFERENCES hold (hold_id) ON DELETE CASCADE,
        event_id         uuid NOT NULL,
        seat_id          uuid NOT NULL REFERENCES seat (seat_id),
        status           text NOT NULL CHECK (status IN ('HELD', 'SOLD', 'EXPIRED', 'RELEASED')),
        held_until       timestamptz NOT NULL,
        unit_price_minor bigint CHECK (unit_price_minor >= 0),
        PRIMARY KEY (hold_id, seat_id)
    )""",
    # A lo sumo una asignación activa por (evento, asiento): el invariante de 0 dobles ventas (ADR 002)
    "CREATE UNIQUE INDEX uq_seat_active ON seat_allocation (event_id, seat_id) WHERE status IN ('HELD', 'SOLD')",
    "CREATE INDEX ix_seat_allocation_due ON seat_allocation (held_until) WHERE status = 'HELD'",
    """CREATE TABLE zone_hold (
        hold_id          uuid NOT NULL REFERENCES hold (hold_id) ON DELETE CASCADE,
        zone_id          uuid NOT NULL REFERENCES zone_inventory (zone_id),
        qty              integer NOT NULL CHECK (qty > 0),
        status           text NOT NULL CHECK (status IN ('HELD', 'SOLD', 'EXPIRED', 'RELEASED')),
        held_until       timestamptz NOT NULL,
        unit_price_minor bigint CHECK (unit_price_minor >= 0),
        PRIMARY KEY (hold_id, zone_id)
    )""",
    "CREATE INDEX ix_zone_hold_zone_due ON zone_hold (zone_id, held_until) WHERE status = 'HELD'",
]


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for table in ("zone_hold", "seat_allocation", "hold", "zone_inventory", "seat", "inventory_section"):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
