import asyncio
import uuid
from collections.abc import Callable

from app.application.ports import Clock, PaymentGatewayPort, UnitOfWork
from app.domain.payment import PaymentStatus
from app.domain.refund import Refund


class RefundService:
    """Consumidor de `payments.refund.requested.v1` (D11). Se ejecuta dentro de `process_event`: inbox y efecto
    comparten transacción. El reembolso es único por `refund_id` aunque el mensaje llegue repetido o con otro
    `message_id`; la pasarela también es idempotente por `refund_id`: reintentar tras una falla no lo duplica."""

    def __init__(
        self, uow_factory: Callable[[], UnitOfWork], gateway: PaymentGatewayPort, clock: Clock, timeout_s: float = 5.0
    ):
        self._uow_factory = uow_factory
        self._gateway = gateway
        self._clock = clock
        self._timeout_s = timeout_s

    async def handle(self, uow: UnitOfWork, envelope: dict) -> None:
        payment_id = uuid.UUID(envelope["payload"]["payment_id"])
        refund_id = uuid.UUID(envelope["payload"]["refund_id"])
        refund = Refund.request(refund_id, payment_id)
        if not await uow.refunds.add(refund):
            return  # el refund_id ya se procesó (otro message_id): sin segundo reembolso ni segundo evento

        payment = await uow.payments.get(payment_id)
        if payment is None:
            await self._fail(uow, refund, "PAYMENT_NOT_FOUND")
        elif payment.status != PaymentStatus.SUCCEEDED:
            await self._fail(uow, refund, "PAYMENT_NOT_SUCCEEDED")  # sin llamar a la pasarela
        else:
            result = await asyncio.wait_for(
                self._gateway.refund(
                    refund_id=str(refund_id),
                    idempotency_key=payment.idempotency_key,
                    amount_minor=payment.amount.amount_minor,
                ),
                timeout=self._timeout_s,
            )
            if not result.success:
                await self._fail(uow, refund, result.reason or "GATEWAY_REJECTED")
                return
            expected_version = payment.version
            payment.transition_to(PaymentStatus.REFUNDED)
            await uow.payments.save(payment, expected_version)
            await uow.refunds.save(refund.complete())
            await uow.outbox.add(
                "payments.refund.completed.v1",
                str(payment_id),
                {"payment_id": str(payment_id), "refund_id": str(refund_id)},
            )

    @staticmethod
    async def _fail(uow: UnitOfWork, refund: Refund, reason: str) -> None:
        await uow.refunds.save(refund.fail(reason))
        await uow.outbox.add(
            "payments.refund.failed.v1",
            str(refund.payment_id),
            {"payment_id": str(refund.payment_id), "refund_id": str(refund.refund_id), "reason": reason},
        )
