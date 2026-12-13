"""Entidades y máquina de estados de devoluciones y auditoría (ADR 008 rev. 2)."""

import uuid
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum

from ticketing_app.domain.errors import InvalidTransition
from ticketing_app.domain.ids import OrderId, UserId


class RefundStatus(StrEnum):
    REQUESTED = "REQUESTED"
    REFUND_IN_PROGRESS = "REFUND_IN_PROGRESS"
    COMPLETED = "COMPLETED"
    REJECTED = "REJECTED"
    FAILED = "FAILED"


class RefundKind(StrEnum):
    CUSTOMER_REQUEST = "CUSTOMER_REQUEST"
    EVENT_CANCELLED = "EVENT_CANCELLED"
    LATE_PAYMENT = "LATE_PAYMENT"


class RefundAuditAction(StrEnum):
    REQUESTED = "REQUESTED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    AUTO_CANCELLED = "AUTO_CANCELLED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


ACTIVE_REFUND_STATUSES = frozenset({RefundStatus.REQUESTED, RefundStatus.REFUND_IN_PROGRESS})


@dataclass(frozen=True)
class RefundAuditEntry:
    audit_id: uuid.UUID
    refund_id: uuid.UUID
    order_id: OrderId
    actor_id: UserId | None
    actor_role: str
    action: RefundAuditAction
    note: str | None
    created_at: datetime

    @classmethod
    def create(
        cls,
        *,
        refund_id: uuid.UUID,
        order_id: OrderId,
        actor_id: UserId | None,
        actor_role: str,
        action: RefundAuditAction,
        now: datetime,
        note: str | None = None,
    ) -> "RefundAuditEntry":
        return cls(
            audit_id=uuid.uuid4(),
            refund_id=refund_id,
            order_id=order_id,
            actor_id=actor_id,
            actor_role=actor_role,
            action=action,
            note=note,
            created_at=now,
        )


@dataclass(frozen=True)
class Refund:
    """Devolución con id propio por intento (uuid4), versionado optimista y semántica unívoca (ADR 008 rev. 2)."""

    refund_id: uuid.UUID
    order_id: OrderId
    payment_id: str
    status: RefundStatus
    reason: str
    kind: RefundKind = RefundKind.LATE_PAYMENT
    user_id: UserId | None = None
    event_id: uuid.UUID | None = None
    version: int = 1
    created_at: datetime | None = None
    decided_by: UserId | None = None
    decided_at: datetime | None = None
    decision_note: str | None = None

    @classmethod
    def request_by_customer(
        cls,
        *,
        order_id: OrderId,
        payment_id: str,
        user_id: UserId,
        event_id: uuid.UUID,
        reason: str,
        now: datetime,
    ) -> "Refund":
        """Solicitud de cliente: nace en REQUESTED (tickets siguen ISSUED e inventario SOLD)."""
        return cls(
            refund_id=uuid.uuid4(),
            order_id=order_id,
            payment_id=payment_id,
            status=RefundStatus.REQUESTED,
            reason=reason,
            kind=RefundKind.CUSTOMER_REQUEST,
            user_id=user_id,
            event_id=event_id,
            version=1,
            created_at=now,
        )

    @classmethod
    def request_automatic(
        cls,
        *,
        order_id: OrderId,
        payment_id: str,
        reason: str,
        kind: RefundKind,
        now: datetime | None = None,
        user_id: UserId | None = None,
        event_id: uuid.UUID | None = None,
    ) -> "Refund":
        """Reembolso automático (LATE_PAYMENT o EVENT_CANCELLED): nace directo en REFUND_IN_PROGRESS."""
        if kind == RefundKind.CUSTOMER_REQUEST:
            raise ValueError("Un reembolso automático debe ser LATE_PAYMENT o EVENT_CANCELLED")
        return cls(
            refund_id=uuid.uuid4(),
            order_id=order_id,
            payment_id=payment_id,
            status=RefundStatus.REFUND_IN_PROGRESS,
            reason=reason,
            kind=kind,
            user_id=user_id,
            event_id=event_id,
            version=1,
            created_at=now,
        )

    @classmethod
    def request(
        cls,
        order_id: OrderId,
        payment_id: str,
        reason: str,
        *,
        now: datetime | None = None,
        user_id: UserId | None = None,
        event_id: uuid.UUID | None = None,
    ) -> "Refund":
        """Atajo para reembolso automático por pago tardío (LATE_PAYMENT → REFUND_IN_PROGRESS)."""
        return cls.request_automatic(
            order_id=order_id,
            payment_id=payment_id,
            reason=reason,
            kind=RefundKind.LATE_PAYMENT,
            now=now,
            user_id=user_id,
            event_id=event_id,
        )

    def approve(self, admin_id: UserId, now: datetime, note: str | None = None) -> "Refund":
        if self.status != RefundStatus.REQUESTED:
            raise InvalidTransition(f"Refund {self.status}: solo un refund REQUESTED puede aprobarse")
        return replace(
            self,
            status=RefundStatus.REFUND_IN_PROGRESS,
            version=self.version + 1,
            decided_by=admin_id,
            decided_at=now,
            decision_note=note,
        )

    def promote_on_event_cancelled(self, now: datetime, note: str | None = None) -> "Refund":
        if self.status != RefundStatus.REQUESTED:
            raise InvalidTransition(f"Refund {self.status}: solo un refund REQUESTED puede promoverse")
        return replace(
            self,
            status=RefundStatus.REFUND_IN_PROGRESS,
            kind=RefundKind.EVENT_CANCELLED,
            version=self.version + 1,
            decided_at=now,
            decision_note=note or "EVENT_CANCELLED",
        )

    def reject(self, admin_id: UserId, now: datetime, reason: str) -> "Refund":
        if self.status != RefundStatus.REQUESTED:
            raise InvalidTransition(f"Refund {self.status}: solo un refund REQUESTED puede rechazarse")
        return replace(
            self,
            status=RefundStatus.REJECTED,
            version=self.version + 1,
            decided_by=admin_id,
            decided_at=now,
            decision_note=reason,
        )

    def complete(self) -> "Refund":
        if self.status != RefundStatus.REFUND_IN_PROGRESS:
            raise InvalidTransition(f"Refund {self.status}: solo un refund REFUND_IN_PROGRESS puede completarse")
        return replace(self, status=RefundStatus.COMPLETED, version=self.version + 1)

    def fail(self, reason: str) -> "Refund":
        if self.status != RefundStatus.REFUND_IN_PROGRESS:
            raise InvalidTransition(f"Refund {self.status}: solo un refund REFUND_IN_PROGRESS puede fallar")
        return replace(self, status=RefundStatus.FAILED, reason=reason, version=self.version + 1)

    @property
    def releases_inventory_on_completion(self) -> bool:
        """Solo las devoluciones de órdenes PAID liberan inventario; en LATE_PAYMENT ya estaba liberado."""
        return self.kind in (RefundKind.CUSTOMER_REQUEST, RefundKind.EVENT_CANCELLED)
