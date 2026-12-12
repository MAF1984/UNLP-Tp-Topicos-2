"""Tarea 4.3: hold_service (crear, liberar, expirar) con fakes; no distingue la modalidad de inventario."""

import inspect
import uuid
from datetime import timedelta

import pytest

from tests.ticketing.fakes_ticketing import FakeUnitOfWork, InMemoryDb
from tests.ticketing.support_ticketing import USER_A, USER_B
from ticketing_app.domain.errors import (
    HoldNotFound,
    LimitExceeded,
    SeatNotFound,
    SeatUnavailable,
    StaleVersion,
    ZoneSoldOut,
)
from ticketing_app.domain.hold import HoldStatus
from ticketing_app.domain.identity import Identity
from ticketing_app.domain.ids import HoldId, SeatId, ZoneId

EVENT = uuid.uuid4()
ALICE, BOB = Identity(USER_A), Identity(USER_B)


@pytest.fixture
def db():
    d = InMemoryDb()
    d.seats = [SeatId.new() for _ in range(8)]
    for seat in d.seats:
        d.add_seat(EVENT, seat, 1500)
    d.zone = ZoneId.new()
    d.add_zone(d.zone, capacity=10, price_minor=800)
    return d


@pytest.fixture
def service(db, clock):
    from ticketing_app.application.hold_service import HoldService

    return HoldService(uow_factory=lambda: FakeUnitOfWork(db), clock=clock)


@pytest.mark.asyncio
async def test_crear_hold_de_asientos_lo_persiste_y_reserva(service, db, clock):
    """
    GIVEN asientos libres
    WHEN un cliente crea un hold con dos asientos
    THEN el hold queda HELD (vence en 10 min), persistido, con los asientos retenidos
    """
    hold = await service.create_hold(ALICE, event_id=EVENT, seat_ids=db.seats[:2], zones=())
    assert hold.status == HoldStatus.HELD and hold.version == 1
    assert hold.held_until == clock.now() + timedelta(minutes=10)
    assert str(hold.user_id) == USER_A
    assert db.holds[hold.hold_id].seat_ids == tuple(db.seats[:2])
    assert {k[1] for k in db.seat_active} == set(db.seats[:2])


@pytest.mark.asyncio
async def test_crear_hold_de_zona_decrementa_el_cupo(service, db):
    """
    GIVEN una zona con 10 entradas
    WHEN se crea un hold de 3 entradas
    THEN available baja a 7
    """
    await service.create_hold(ALICE, event_id=EVENT, seat_ids=(), zones=[(db.zone, 3)])
    assert db.zone_available[db.zone] == 7


@pytest.mark.asyncio
async def test_hold_mixto_usa_el_mismo_camino_para_asientos_y_zonas(service, db):
    """
    GIVEN un pedido con asientos y zona a la vez
    WHEN se crea el hold
    THEN ambas modalidades se reservan en una sola operación
    """
    await service.create_hold(ALICE, event_id=EVENT, seat_ids=db.seats[:1], zones=[(db.zone, 2)])
    assert len(db.seat_active) == 1 and db.zone_available[db.zone] == 8


def test_el_servicio_no_distingue_la_modalidad_de_inventario():
    """
    GIVEN el código de hold_service
    WHEN se inspecciona
    THEN no referencia SeatInventory ni ZoneInventory (solo InventoryStrategy a través del UnitOfWork)
    """
    import ticketing_app.application.hold_service as module

    source = inspect.getsource(module)
    assert "SeatInventory" not in source and "ZoneInventory" not in source


@pytest.mark.asyncio
async def test_si_un_asiento_esta_ocupado_nada_queda_retenido_ni_persistido(service, db):
    """
    GIVEN el segundo asiento ya retenido por otro cliente
    WHEN se pide un hold con [libre, ocupado]
    THEN falla con SeatUnavailable y no queda ni hold ni asiento retenido por el segundo pedido
    """
    await service.create_hold(BOB, event_id=EVENT, seat_ids=db.seats[1:2], zones=())
    with pytest.raises(SeatUnavailable):
        await service.create_hold(ALICE, event_id=EVENT, seat_ids=db.seats[:2], zones=())
    assert len(db.holds) == 1 and len(db.seat_active) == 1


@pytest.mark.asyncio
async def test_zona_agotada_revierte_incluso_los_asientos_ya_reservados(service, db):
    """
    GIVEN una zona con solo 5 entradas libres y un asiento libre en el mismo pedido
    WHEN se crea un hold mixto que pide 6 entradas
    THEN falla con ZoneSoldOut y el rollback también libera el asiento
    """
    await service.create_hold(BOB, event_id=EVENT, seat_ids=(), zones=[(db.zone, 5)])
    with pytest.raises(ZoneSoldOut):
        await service.create_hold(ALICE, event_id=EVENT, seat_ids=db.seats[:1], zones=[(db.zone, 6)])
    assert len(db.holds) == 1 and db.seat_active == {} and db.zone_available[db.zone] == 5


@pytest.mark.asyncio
async def test_los_limites_se_validan_antes_de_tocar_el_inventario(service, db):
    """
    GIVEN un pedido de 7 asientos
    WHEN se crea el hold
    THEN falla con LimitExceeded y no se abre ninguna reserva
    """
    with pytest.raises(LimitExceeded):
        await service.create_hold(ALICE, event_id=EVENT, seat_ids=db.seats[:7], zones=())
    assert db.seat_active == {} and db.holds == {}


@pytest.mark.asyncio
async def test_liberar_restituye_el_inventario(service, db):
    """
    GIVEN un hold de un asiento y 3 entradas de zona
    WHEN el dueño lo libera con la versión vigente
    THEN queda RELEASED (version 2), el asiento se libera y el cupo vuelve a 10
    """
    hold = await service.create_hold(ALICE, event_id=EVENT, seat_ids=db.seats[:1], zones=[(db.zone, 3)])
    released = await service.release_hold(ALICE, hold.hold_id, expected_version=1)
    assert (released.status, released.version) == (HoldStatus.RELEASED, 2)
    assert db.seat_active == {} and db.zone_available[db.zone] == 10
    assert db.holds[hold.hold_id].status == HoldStatus.RELEASED


@pytest.mark.asyncio
async def test_liberar_con_version_vieja_o_hold_ajeno_falla(service, db):
    """
    GIVEN un hold de Alice
    WHEN se libera con If-Match viejo, o lo intenta Bob, o el id no existe
    THEN StaleVersion, HoldNotFound y HoldNotFound; el hold sigue HELD
    """
    hold = await service.create_hold(ALICE, event_id=EVENT, seat_ids=db.seats[:1], zones=())
    with pytest.raises(StaleVersion):
        await service.release_hold(ALICE, hold.hold_id, expected_version=7)
    with pytest.raises(HoldNotFound):
        await service.release_hold(BOB, hold.hold_id, expected_version=1)
    with pytest.raises(HoldNotFound):
        await service.release_hold(ALICE, HoldId.new(), expected_version=1)
    assert db.holds[hold.hold_id].status == HoldStatus.HELD


@pytest.mark.asyncio
async def test_expirar_procesa_solo_los_vencidos_y_restituye_una_vez(service, db, clock):
    """
    GIVEN un hold vencido de zona (3 entradas) y otro vigente
    WHEN corre la expiración dos veces
    THEN el vencido pasa a EXPIRED y devuelve su cupo una sola vez; el vigente no se toca
    """
    old = await service.create_hold(ALICE, event_id=EVENT, seat_ids=(), zones=[(db.zone, 3)])
    clock.advance(minutes=11)
    fresh = await service.create_hold(BOB, event_id=EVENT, seat_ids=db.seats[:1], zones=())

    assert await service.expire_due() == 1
    assert await service.expire_due() == 0
    assert db.holds[old.hold_id].status == HoldStatus.EXPIRED and db.holds[old.hold_id].version == 2
    assert db.holds[fresh.hold_id].status == HoldStatus.HELD
    assert db.zone_available[db.zone] == 10
    assert len(db.seat_active) == 1


@pytest.mark.asyncio
async def test_el_hold_guarda_una_copia_del_precio_vigente_al_crearse(service, db):
    """
    GIVEN asientos a 1500 y una zona a 800 en la proyección de Catalog
    WHEN se crea un hold con 2 asientos y 3 entradas de zona
    THEN el hold persiste la moneda y el precio unitario de cada línea, y price() suma 2 x 1500 + 3 x 800
    """
    hold = await service.create_hold(ALICE, event_id=EVENT, seat_ids=db.seats[:2], zones=[(db.zone, 3)])
    stored = db.holds[hold.hold_id]
    assert stored.currency == "ARS"
    assert stored.unit_prices == {str(db.seats[0]): 1500, str(db.seats[1]): 1500, str(db.zone): 800}
    assert stored.price().amount_minor == 5400


@pytest.mark.asyncio
async def test_cambiar_el_precio_del_catalogo_no_altera_holds_ya_creados(service, db):
    """
    GIVEN un hold ya creado
    WHEN el catálogo sube el precio del asiento y de la zona
    THEN el hold conserva su copia (price() no cambia) y un hold nuevo toma el precio nuevo
    """
    old = await service.create_hold(ALICE, event_id=EVENT, seat_ids=db.seats[:1], zones=[(db.zone, 1)])
    db.seat_known[(EVENT, db.seats[1])] = 2000
    db.seat_known[(EVENT, db.seats[0])] = 2000
    db.zone_price[db.zone] = 1000

    assert db.holds[old.hold_id].price().amount_minor == 1500 + 800
    new = await service.create_hold(BOB, event_id=EVENT, seat_ids=db.seats[1:2], zones=[(db.zone, 1)])
    assert db.holds[new.hold_id].price().amount_minor == 2000 + 1000


@pytest.mark.asyncio
async def test_un_asiento_inexistente_se_detecta_al_cotizar_y_no_deja_rastros(service, db):
    """
    GIVEN un asiento que no existe en la proyección de Catalog
    WHEN se crea el hold
    THEN falla con SeatNotFound y no se persiste nada
    """
    with pytest.raises(SeatNotFound):
        await service.create_hold(ALICE, event_id=EVENT, seat_ids=[SeatId.new()], zones=())
    assert db.holds == {} and db.seat_active == {}


def _idem(key="k1"):
    from ticketing_app.application.ports import IdempotencyRequest

    return IdempotencyRequest(user_id=USER_A, method="POST", route="/holds", key=key, request_hash="h")


@pytest.mark.asyncio
async def test_crear_hold_completa_la_clave_en_la_misma_transaccion(service, db, clock):
    """
    GIVEN una clave K reservada
    WHEN se crea el hold con esa clave
    THEN K queda COMPLETED con la respuesta 201 del hold; si la reserva falla, K sigue IN_PROGRESS (rollback)
    """
    from ticketing_app.application.ports import IdempotencyOutcome

    idem, uow = _idem(), FakeUnitOfWork(db)
    await uow.idempotency.begin(idem, clock.now())
    hold = await service.create_hold(ALICE, event_id=EVENT, seat_ids=db.seats[:1], zones=(), idempotency=idem)
    replay = await uow.idempotency.begin(idem, clock.now())
    assert (replay.outcome, replay.response_status) == (IdempotencyOutcome.REPLAY, 201)
    assert replay.response_body["hold_id"] == str(hold.hold_id) and replay.response_body["status"] == "HELD"

    failing = _idem("k2")
    await uow.idempotency.begin(failing, clock.now())
    with pytest.raises(SeatUnavailable):
        await service.create_hold(BOB, event_id=EVENT, seat_ids=db.seats[:1], zones=(), idempotency=failing)
    assert (await uow.idempotency.begin(failing, clock.now())).outcome == IdempotencyOutcome.IN_PROGRESS


@pytest.mark.asyncio
async def test_liberar_hold_completa_la_clave_con_200(service, db, clock):
    """
    GIVEN un hold y una clave K reservada
    WHEN se libera con K
    THEN K queda COMPLETED con 200 y el hold RELEASED
    """
    from ticketing_app.application.ports import IdempotencyOutcome

    hold = await service.create_hold(ALICE, event_id=EVENT, seat_ids=db.seats[:1], zones=())
    idem, uow = _idem("k3"), FakeUnitOfWork(db)
    await uow.idempotency.begin(idem, clock.now())
    await service.release_hold(ALICE, hold.hold_id, expected_version=1, idempotency=idem)
    replay = await uow.idempotency.begin(idem, clock.now())
    assert (replay.outcome, replay.response_status, replay.response_body["status"]) == (
        IdempotencyOutcome.REPLAY, 200, "RELEASED",
    )


# ------------------------------------------------------------------ DELETE de un hold con orden asociada (HOLD_HAS_ORDER)
@pytest.mark.asyncio
async def test_no_se_puede_liberar_un_hold_que_ya_tiene_una_orden(service, db, clock):
    """
    GIVEN un hold con una orden asociada (aunque el pago todavía no se haya resuelto)
    WHEN su dueño intenta liberarlo con la versión vigente
    THEN lanza HoldHasOrder (409) y ni el hold ni la orden ni el inventario cambian
    """
    from tests.ticketing.fakes_ticketing import FakePaymentsClient
    from ticketing_app.application.order_service import OrderService
    from ticketing_app.domain.errors import HoldHasOrder

    hold = await service.create_hold(ALICE, event_id=EVENT, seat_ids=db.seats[:1], zones=[(db.zone, 2)])
    created = await OrderService(lambda: FakeUnitOfWork(db, clock), FakePaymentsClient(db), clock).create_order(ALICE, hold.hold_id)
    stored_hold, order_id = db.holds[hold.hold_id], created.body["order_id"]
    version = stored_hold.version
    order_before = {k: v for k, v in vars(next(iter(db.orders.values()))).items()}

    with pytest.raises(HoldHasOrder):
        await service.release_hold(ALICE, hold.hold_id, expected_version=version)

    assert (db.holds[hold.hold_id].status, db.holds[hold.hold_id].version) == (HoldStatus.HELD, version)
    assert {k: v for k, v in vars(next(iter(db.orders.values()))).items()} == order_before and order_id
    assert len(db.seat_active) == 1 and db.zone_available[db.zone] == 8
    assert db.events("ticketing.order.failed.v1") == []


@pytest.mark.asyncio
async def test_un_hold_sin_orden_se_sigue_pudiendo_liberar(service, db):
    """GIVEN un hold sin orden WHEN su dueño lo libera THEN queda RELEASED (el comportamiento de siempre)"""
    hold = await service.create_hold(ALICE, event_id=EVENT, seat_ids=db.seats[:1], zones=())
    released = await service.release_hold(ALICE, hold.hold_id, expected_version=1)
    assert released.status == HoldStatus.RELEASED


# --------------------------------------------------------------------------- eventos cancelados (design D9)
def _set_sale(db, status, event_id=EVENT):
    from datetime import UTC, datetime

    from ticketing_app.application.ports import EventSale, EventSaleStatus

    db.event_sales[event_id] = EventSale(event_id, EventSaleStatus(status), datetime(2026, 12, 1, tzinfo=UTC))


@pytest.mark.asyncio
async def test_un_evento_cancelado_rechaza_holds_sin_tocar_el_inventario(service, db):
    """
    GIVEN un evento con event_sale CANCELLED y un asiento y una zona libres
    WHEN un cliente intenta crear un hold
    THEN lanza EventNotOnSale, no crea hold ni consume inventario
    """
    from ticketing_app.domain.errors import EventNotOnSale

    _set_sale(db, "CANCELLED")
    with pytest.raises(EventNotOnSale):
        await service.create_hold(ALICE, event_id=EVENT, seat_ids=db.seats[:1], zones=[(db.zone, 2)])

    assert db.holds == {} and db.seat_active == {} and db.zone_available[db.zone] == 10


@pytest.mark.asyncio
async def test_un_evento_en_venta_o_sin_event_sale_admite_holds(service, db):
    """
    GIVEN un evento ON_SALE y otro sin fila de event_sale (inventario sembrado a mano)
    WHEN se crea un hold en cada uno
    THEN ambos se crean (sin event_sale el comportamiento anterior no cambia)
    """
    _set_sale(db, "ON_SALE")
    assert (await service.create_hold(ALICE, event_id=EVENT, seat_ids=db.seats[:1], zones=())).status == HoldStatus.HELD

    other_event, other_seat = uuid.uuid4(), SeatId.new()
    db.add_seat(other_event, other_seat, 1500)
    assert (await service.create_hold(ALICE, event_id=other_event, seat_ids=[other_seat], zones=())).status == HoldStatus.HELD


@pytest.mark.asyncio
async def test_un_hold_previo_a_la_cancelacion_sigue_su_curso_y_crea_la_orden(service, db, clock):
    """
    GIVEN un hold HELD vigente y el evento cancelado después
    WHEN el cliente crea la orden con ese hold
    THEN la orden se crea con el flujo normal de pago y el hold sigue HELD
    """
    from tests.ticketing.fakes_ticketing import FakePaymentsClient
    from ticketing_app.application.order_service import OrderService

    hold = await service.create_hold(ALICE, event_id=EVENT, seat_ids=db.seats[:1], zones=())
    _set_sale(db, "CANCELLED")
    payments = FakePaymentsClient(db)
    payments.script.append({"payment_id": "pay-1", "status": "UNKNOWN"})

    result = await OrderService(lambda: FakeUnitOfWork(db, clock), payments, clock).create_order(ALICE, hold.hold_id)

    assert result.body["order_id"]
    assert db.holds[hold.hold_id].status == HoldStatus.HELD
