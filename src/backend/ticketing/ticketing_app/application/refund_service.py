"""Caso de uso de devoluciones con aprobación administrativa, idempotencia y auditoría (ADR 008 rev. 2)."""

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from ticketing_app.application.ports import Clock, IdempotencyRequest, UnitOfWork
from ticketing_app.domain.errors import (
    Forbidden,
    InvalidRequest,
    OrderNotFound,
    OrderNotPaid,
    RefundAlreadyActive,
    RefundInvalidState,
    RefundNotFound,
    RefundWindowClosed,
)
from ticketing_app.domain.identity import Identity
from ticketing_app.domain.ids import OrderId, UserId
from ticketing_app.domain.order import OrderStatus
from ticketing_app.domain.refund import Refund, RefundAuditAction, RefundAuditEntry, RefundStatus
from ticketing_app.domain.ticket import TicketStatus

logger = logging.getLogger("ticketing.refunds")

DEFAULT_MIN_HOURS_BEFORE_EVENT = 48.0


def serialize_refund(refund: Refund) -> dict:
    return {
        "refund_id": str(refund.refund_id),
        "order_id": str(refund.order_id),
        "payment_id": refund.payment_id,
        "user_id": str(refund.user_id) if refund.user_id is not None else None,
        "event_id": str(refund.event_id) if refund.event_id is not None else None,
        "status": refund.status.value,
        "kind": refund.kind.value,
        "reason": refund.reason,
        "decision_note": refund.decision_note,
        "decided_by": str(refund.decided_by) if refund.decided_by is not None else None,
        "decided_at": refund.decided_at.isoformat() if refund.decided_at is not None else None,
        "version": refund.version,
        "created_at": refund.created_at.isoformat() if refund.created_at is not None else None,
    }


@dataclass(frozen=True)
class RefundCommandResult:
    status_code: int
    body: dict


class RefundService:
    """Orquesta solicitudes de devolución de clientes y decisiones de administradores (ADR 008 rev. 2)."""

    def __init__(
        self,
        uow_factory: Callable[[], UnitOfWork],
        clock: Clock,
        *,
        min_hours_before_event: float = DEFAULT_MIN_HOURS_BEFORE_EVENT,
        on_metric: Callable[[str, str], None] | None = None,
    ):
        self._uow_factory = uow_factory
        self._clock = clock
        self._min_window = timedelta(hours=max(0.0, float(min_hours_before_event)))
        self._on_metric = on_metric

    def _record_metric(self, status: RefundStatus, kind: str) -> None:
        if self._on_metric is not None:
            self._on_metric(status.value, kind)

    async def request_refund(
        self,
        identity: Identity,
        *,
        order_id: OrderId,
        reason: str = "",
        idempotency: IdempotencyRequest | None = None,
    ) -> RefundCommandResult:
        if identity.role != "client":
            raise Forbidden("Solo el rol client puede solicitar devoluciones")

        now = self._clock.now()
        actor_uid = UserId.parse(identity.user_id)
        async with self._uow_factory() as uow:
            order = await uow.orders.get(order_id)
            if order is None or str(order.user_id) != identity.user_id:
                raise OrderNotFound()
            if order.status != OrderStatus.PAID or not order.payment_id:
                raise OrderNotPaid()

            hold = await uow.holds.get(order.hold_id)
            if hold is None:
                raise OrderNotFound()

            event_sale = await uow.catalog.get_event_sale(hold.event_id)
            if (
                event_sale is not None
                and event_sale.starts_at is not None
                and self._min_window > timedelta(0)
                and (event_sale.starts_at - now) < self._min_window
            ):
                raise RefundWindowClosed()

            refund = Refund.request_by_customer(
                order_id=order.order_id,
                payment_id=order.payment_id,
                user_id=actor_uid,
                event_id=hold.event_id,
                reason=(reason or "").strip(),
                now=now,
            )
            if not await uow.refunds.add(refund):
                raise RefundAlreadyActive()

            await uow.refunds.add_audit(
                RefundAuditEntry.create(
                    refund_id=refund.refund_id,
                    order_id=order.order_id,
                    actor_id=actor_uid,
                    actor_role=identity.role,
                    action=RefundAuditAction.REQUESTED,
                    now=now,
                    note=refund.reason or None,
                )
            )
            body = serialize_refund(refund)
            if idempotency is not None:
                await uow.idempotency.complete(idempotency, 201, body, now)

        self._record_metric(refund.status, refund.kind.value)
        logger.info(
            "Solicitud de devolución creada: refund_id=%s order_id=%s event_id=%s",
            refund.refund_id,
            order.order_id,
            hold.event_id,
        )
        return RefundCommandResult(status_code=201, body=body)

    async def list_refunds(
        self,
        identity: Identity,
        *,
        status: RefundStatus | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict:
        if identity.role not in ("client", "admin"):
            raise Forbidden("Solo client o admin pueden consultar devoluciones")
        if page < 1 or not (1 <= page_size <= 50):
            raise InvalidRequest("page debe ser >= 1 y page_size entre 1 y 50")
        owner_filter: UserId | None = UserId.parse(identity.user_id) if identity.role == "client" else None
        async with self._uow_factory() as uow:
            items, total = await uow.refunds.list_refunds(
                user_id=owner_filter, status=status, page=page, page_size=page_size
            )
        return {
            "items": [serialize_refund(r) for r in items],
            "total": total,
            "page": page,
            "page_size": page_size,
        }

    async def get_refund(self, identity: Identity, refund_id: uuid.UUID) -> dict:
        if identity.role not in ("client", "admin"):
            raise Forbidden("Solo client o admin pueden consultar devoluciones")
        async with self._uow_factory() as uow:
            refund = await uow.refunds.get(refund_id)
        if refund is None:
            raise RefundNotFound()
        if identity.role == "client" and (refund.user_id is None or str(refund.user_id) != identity.user_id):
            raise RefundNotFound()
        return serialize_refund(refund)

    async def approve_refund(self, identity: Identity, refund_id: uuid.UUID, *, note: str | None = None) -> dict:
        if identity.role != "admin":
            raise Forbidden("Solo el rol admin puede aprobar devoluciones")
        now = self._clock.now()
        admin_uid = UserId.parse(identity.user_id)
        async with self._uow_factory() as uow:
            refund = await uow.refunds.get(refund_id)
            if refund is None:
                raise RefundNotFound()
            if refund.status != RefundStatus.REQUESTED:
                raise RefundInvalidState(f"No se puede aprobar un refund en estado {refund.status}")

            expected_version = refund.version
            approved = refund.approve(admin_uid, now, note=(note or "").strip() or None)
            await uow.refunds.save(approved, expected_version=expected_version)
            await uow.tickets.set_status_by_order(approved.order_id, TicketStatus.REFUND_IN_PROGRESS)
            await uow.refunds.add_audit(
                RefundAuditEntry.create(
                    refund_id=approved.refund_id,
                    order_id=approved.order_id,
                    actor_id=admin_uid,
                    actor_role=identity.role,
                    action=RefundAuditAction.APPROVED,
                    now=now,
                    note=approved.decision_note,
                )
            )
            await uow.outbox.add(
                "payments.refund.requested.v1",
                str(approved.order_id),
                {
                    "payment_id": approved.payment_id,
                    "refund_id": str(approved.refund_id),
                    "order_id": str(approved.order_id),
                },
            )
        self._record_metric(approved.status, approved.kind.value)
        logger.info(
            "Devolución aprobada y encolada hacia Payments: refund_id=%s order_id=%s admin=%s",
            approved.refund_id,
            approved.order_id,
            identity.user_id,
        )
        return serialize_refund(approved)

    async def reject_refund(self, identity: Identity, refund_id: uuid.UUID, *, reason: str) -> dict:
        if identity.role != "admin":
            raise Forbidden("Solo el rol admin puede rechazar devoluciones")
        clean_reason = (reason or "").strip()
        if not clean_reason:
            raise InvalidRequest("El motivo del rechazo es obligatorio")
        now = self._clock.now()
        admin_uid = UserId.parse(identity.user_id)
        async with self._uow_factory() as uow:
            refund = await uow.refunds.get(refund_id)
            if refund is None:
                raise RefundNotFound()
            if refund.status != RefundStatus.REQUESTED:
                raise RefundInvalidState(f"No se puede rechazar un refund en estado {refund.status}")

            expected_version = refund.version
            rejected = refund.reject(admin_uid, now, reason=clean_reason)
            await uow.refunds.save(rejected, expected_version=expected_version)
            await uow.refunds.add_audit(
                RefundAuditEntry.create(
                    refund_id=rejected.refund_id,
                    order_id=rejected.order_id,
                    actor_id=admin_uid,
                    actor_role=identity.role,
                    action=RefundAuditAction.REJECTED,
                    now=now,
                    note=clean_reason,
                )
            )
        self._record_metric(rejected.status, rejected.kind.value)
        logger.info(
            "Devolución rechazada: refund_id=%s order_id=%s admin=%s",
            rejected.refund_id,
            rejected.order_id,
            identity.user_id,
        )
        return serialize_refund(rejected)
