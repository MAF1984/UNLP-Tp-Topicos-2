"""Contrato del Outbox (D9): lo cumplen el fake en memoria y el adaptador PostgreSQL."""

import uuid

import pytest

ORDER_PAID = "ticketing.order.paid.v1"


async def check_envelope_and_lifecycle(uow_factory, clock) -> None:
    """add guarda el envelope de D9; claim_pending lo devuelve; mark_published lo retira; record_failure cuenta."""
    aggregate = str(uuid.uuid4())
    async with uow_factory() as uow:
        await uow.outbox.add(ORDER_PAID, aggregate, {"order_id": aggregate, "total_minor": 4600})

    async with uow_factory() as uow:
        (message,) = await uow.outbox.claim_pending(10)
        assert uuid.UUID(message.message_id)
        assert (message.type, message.version, message.aggregate_id) == (ORDER_PAID, 1, aggregate)
        assert message.occurred_at == clock.now()
        assert message.payload == {"order_id": aggregate, "total_minor": 4600}
        assert message.trace_id and message.attempts == 0
        envelope = message.to_envelope()
        assert set(envelope) == {"message_id", "type", "version", "occurred_at", "trace_id", "aggregate_id", "payload"}
        assert envelope["occurred_at"] == clock.now().isoformat()
        await uow.outbox.record_failure(message.message_id, "RuntimeError('rabbit caído')")

    async with uow_factory() as uow:
        (again,) = await uow.outbox.claim_pending(10)
        assert (again.message_id, again.attempts) == (message.message_id, 1)  # sigue pendiente, con un intento
        await uow.outbox.mark_published(again.message_id, clock.now())

    async with uow_factory() as uow:
        assert await uow.outbox.claim_pending(10) == []


async def check_rejects_unversioned_events(uow_factory) -> None:
    """Los eventos se nombran <contexto>.<entidad>.<hecho>.v<N> (AGENTS.md)."""
    async with uow_factory() as uow:
        for bad in ("ticketing.order.paid", "order.paid.v1", "Ticketing.order.paid.v1"):
            with pytest.raises(ValueError):
                await uow.outbox.add(bad, "agg", {})
