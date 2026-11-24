"""Tareas 5.2 a 5.4: adaptadores PostgreSQL de inventario, holds y UnitOfWork (casos de uso sobre BD real)."""

import uuid
from datetime import timedelta

import pytest

from tests.ticketing.inventory_invariants import assert_inventory_invariants
from tests.ticketing.support_ticketing import USER_A, USER_B, make_event, scalar, seed_event
from ticketing_app.domain.errors import SeatNotFound, SeatUnavailable, StaleVersion, ZoneNotFound, ZoneSoldOut
from ticketing_app.domain.identity import Identity
from ticketing_app.domain.ids import HoldId, SeatId, ZoneId

ALICE, BOB = Identity(USER_A), Identity(USER_B)


@pytest.fixture
def service(engine, clock):
    from ticketing_app.application.hold_service import HoldService
    from ticketing_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    return HoldService(uow_factory=lambda: PostgresUnitOfWork(engine), clock=clock)


def _ids(event, seats=(), zones=None):
    return [SeatId.parse(event.seats[s]) for s in seats], [(ZoneId.parse(event.zones[z]), q) for z, q in (zones or {}).items()]


@pytest.mark.asyncio
async def test_crear_hold_persiste_lineas_con_la_copia_del_precio(service, engine):
    """
    GIVEN un evento con 2 asientos a 150000 y una zona a 80000
    WHEN se crea un hold con ambos tipos de inventario
    THEN se persisten el hold (moneda), las asignaciones y la zona con su precio unitario, y Hold.price() cuadra
    """
    event = await seed_event(engine, make_event(seats=("A1", "A2"), zones={"GA": 10}))
    seats, zones = _ids(event, ("A1", "A2"), {"GA": 3})

    hold = await service.create_hold(ALICE, event_id=uuid.UUID(event.event_id), seat_ids=seats, zones=zones)

    assert await scalar(engine, "SELECT currency FROM hold WHERE hold_id = :h", h=str(hold.hold_id)) == "ARS"
    assert await scalar(engine, "SELECT sum(unit_price_minor) FROM seat_allocation WHERE hold_id = :h", h=str(hold.hold_id)) == 300000
    assert await scalar(engine, "SELECT unit_price_minor FROM zone_hold WHERE hold_id = :h", h=str(hold.hold_id)) == 80000
    assert await scalar(engine, "SELECT available FROM zone_inventory WHERE zone_id = :z", z=event.zones["GA"]) == 7
    assert hold.price().amount_minor == 2 * 150000 + 3 * 80000
    await assert_inventory_invariants(engine)


@pytest.mark.asyncio
async def test_asiento_ocupado_y_asiento_inexistente(service, engine):
    """
    GIVEN un asiento ya retenido y otro inexistente
    WHEN otro cliente los pide
    THEN SeatUnavailable (sin dejar retenido el asiento libre del pedido) y SeatNotFound; zona inexistente: ZoneNotFound
    """
    event = await seed_event(engine, make_event(seats=("A1", "A2")))
    eid = uuid.UUID(event.event_id)
    first, _ = _ids(event, ("A1",))
    await service.create_hold(ALICE, event_id=eid, seat_ids=first, zones=())
    both, _ = _ids(event, ("A1", "A2"))
    with pytest.raises(SeatUnavailable):
        await service.create_hold(BOB, event_id=eid, seat_ids=both, zones=())
    assert await scalar(engine, "SELECT count(*) FROM seat_allocation WHERE seat_id = :s", s=event.seats["A2"]) == 0
    with pytest.raises(SeatNotFound):
        await service.create_hold(BOB, event_id=eid, seat_ids=[SeatId.new()], zones=())
    with pytest.raises(ZoneNotFound):
        await service.create_hold(BOB, event_id=eid, seat_ids=(), zones=[(ZoneId.new(), 1)])


@pytest.mark.asyncio
async def test_liberar_y_expirar_restituyen_el_cupo_exactamente_una_vez(service, engine, clock):
    """
    GIVEN un hold de zona (3 de 10) liberado y otro (4) vencido
    WHEN se libera el primero y corre expire_due dos veces
    THEN available vuelve a 10 sin doble restitución y las invariantes se cumplen
    """
    event = await seed_event(engine, make_event(zones={"GA": 10}))
    eid = uuid.UUID(event.event_id)
    _, z3 = _ids(event, (), {"GA": 3})
    _, z4 = _ids(event, (), {"GA": 4})
    first = await service.create_hold(ALICE, event_id=eid, seat_ids=(), zones=z3)
    await service.release_hold(ALICE, first.hold_id, expected_version=1)
    assert await scalar(engine, "SELECT available FROM zone_inventory WHERE zone_id = :z", z=event.zones["GA"]) == 10

    await service.create_hold(BOB, event_id=eid, seat_ids=(), zones=z4)
    clock.advance(minutes=11)
    assert await service.expire_due() == 1
    assert await service.expire_due() == 0
    assert await scalar(engine, "SELECT available FROM zone_inventory WHERE zone_id = :z", z=event.zones["GA"]) == 10
    await assert_inventory_invariants(engine)


@pytest.mark.asyncio
async def test_una_zona_agotada_por_holds_vencidos_se_libera_al_pedir(service, engine, clock):
    """
    GIVEN una zona de 2 agotada por un hold vencido que el job no procesó
    WHEN otro cliente pide 2 entradas
    THEN la disponibilidad evalúa held_until: se expira el hold viejo y el pedido se acepta (D5)
    """
    event = await seed_event(engine, make_event(zones={"GA": 2}))
    eid = uuid.UUID(event.event_id)
    _, two = _ids(event, (), {"GA": 2})
    old = await service.create_hold(ALICE, event_id=eid, seat_ids=(), zones=two)
    with pytest.raises(ZoneSoldOut):
        await service.create_hold(BOB, event_id=eid, seat_ids=(), zones=two)

    clock.advance(minutes=11)
    new = await service.create_hold(BOB, event_id=eid, seat_ids=(), zones=two)

    assert await scalar(engine, "SELECT status FROM hold WHERE hold_id = :h", h=str(old.hold_id)) == "EXPIRED"
    assert await scalar(engine, "SELECT status FROM hold WHERE hold_id = :h", h=str(new.hold_id)) == "HELD"
    assert await scalar(engine, "SELECT available FROM zone_inventory WHERE zone_id = :z", z=event.zones["GA"]) == 0
    await assert_inventory_invariants(engine)


@pytest.mark.asyncio
async def test_repositorio_aplica_lock_optimista_y_propaga_held_until(engine, clock):
    """
    GIVEN un hold persistido con una línea de asiento
    WHEN se extiende y se guarda (version 1) y luego se guarda otra vez con la version vieja
    THEN held_until se propaga a la asignación y el segundo guardado lanza StaleVersion
    """
    from ticketing_app.application.hold_service import HoldService
    from ticketing_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    event = await seed_event(engine, make_event(seats=("A1",)))
    seats, _ = _ids(event, ("A1",))
    hold = await HoldService(lambda: PostgresUnitOfWork(engine), clock).create_hold(
        ALICE, event_id=uuid.UUID(event.event_id), seat_ids=seats, zones=()
    )

    async with PostgresUnitOfWork(engine) as uow:
        loaded = await uow.holds.get(hold.hold_id)
        assert loaded.seat_ids == hold.seat_ids and loaded.unit_prices == hold.unit_prices and loaded.currency == "ARS"
        loaded.extend(clock.now())
        await uow.holds.save(loaded, expected_version=1)

    until = await scalar(engine, "SELECT held_until FROM seat_allocation WHERE hold_id = :h", h=str(hold.hold_id))
    assert until == hold.held_until + timedelta(minutes=3)
    with pytest.raises(StaleVersion):
        async with PostgresUnitOfWork(engine) as uow:
            await uow.holds.save(loaded, expected_version=1)
    assert (await _load(engine, hold.hold_id)).version == 2


async def _load(engine, hold_id: HoldId):
    from ticketing_app.infrastructure.adapters.postgres.uow import PostgresUnitOfWork

    async with PostgresUnitOfWork(engine) as uow:
        return await uow.holds.get(hold_id)


@pytest.mark.asyncio
async def test_rollback_no_deja_rastros_en_la_base(service, engine):
    """
    GIVEN un pedido [libre, ocupado] que falla a mitad de la reserva
    WHEN se hace el rollback del UnitOfWork
    THEN no queda ni el hold ni ninguna asignación del pedido fallido
    """
    event = await seed_event(engine, make_event(seats=("A1", "A2")))
    eid = uuid.UUID(event.event_id)
    only_a2, _ = _ids(event, ("A2",))
    await service.create_hold(ALICE, event_id=eid, seat_ids=only_a2, zones=())
    both, _ = _ids(event, ("A1", "A2"))
    with pytest.raises(SeatUnavailable):
        await service.create_hold(BOB, event_id=eid, seat_ids=both, zones=())
    assert await scalar(engine, "SELECT count(*) FROM hold") == 1
    assert await scalar(engine, "SELECT count(*) FROM seat_allocation") == 1
