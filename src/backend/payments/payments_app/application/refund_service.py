import asyncio
import logging
import uuid
from collections.abc import Callable
from datetime import timedelta

from payments_app.application.ports import Clock, PaymentGatewayPort, UnitOfWork
from payments_app.domain.payment import PaymentStatus
from payments_app.domain.refund import Refund, RefundStatus

logger = logging.getLogger("payments.refunds")
CONSUMER = "payments"


class RefundService:
    """Consumidor de `payments.refund.requested.v1` en tres pasos (D7, D11), sin retener una transacción durante la
    llamada a la pasarela:

    1. Transacción corta 1: inbox + refund PENDING (y, si el pago no existe, no está SUCCEEDED o ya tiene otro refund
       activo, el refund FAILED con su evento). Se confirma antes de llamar a la pasarela.
    2. Llamada a la pasarela fuera de transacción, con plazo e idempotente por `refund_id`.
    3. Transacción corta 2: resultado del refund (COMPLETED o FAILED), pago REFUNDED y evento por Outbox.

    Si el proceso cae entre 1 y 3, o la pasarela falla, el refund queda PENDING: cada intento fallido suma `attempts` y
    programa el próximo con backoff exponencial (base = tiempo de gracia, techo `retry_cap_s`). `resume_pending` lo
    retoma con el MISMO `refund_id`, así que la pasarela nunca reembolsa dos veces. Pasados `alert_after_attempts`
    intentos se loguea un ERROR con el `refund_id` (alerta), pero el refund NUNCA se marca FAILED por una pasarela
    caída: no se asume el fallo.
    Un índice único parcial garantiza un solo refund no FAILED por pago, también bajo concurrencia.
    """

    def __init__(
        self,
        uow_factory: Callable[[], UnitOfWork],
        gateway: PaymentGatewayPort,
        clock: Clock,
        timeout_s: float = 5.0,
        resume_after_s: float = 30.0,
        retry_cap_s: float = 300.0,
        alert_after_attempts: int = 10,
    ):
        self._uow_factory = uow_factory
        self._gateway = gateway
        self._clock = clock
        self._timeout_s = timeout_s
        self._resume_after_s = resume_after_s
        self._grace = timedelta(seconds=resume_after_s)
        self._retry_cap_s = retry_cap_s
        self._alert_after = alert_after_attempts

    async def process(self, envelope: dict) -> bool:
        """Procesa un mensaje. False si es un duplicado (mismo message_id o mismo refund_id ya registrado)."""
        payment_id = uuid.UUID(envelope["payload"]["payment_id"])
        refund_id = uuid.UUID(envelope["payload"]["refund_id"])
        refund = Refund.request(refund_id, payment_id)

        async with self._uow_factory() as uow:  # transacción corta 1
            if not await uow.inbox.first_time(envelope["message_id"], CONSUMER):
                return False
            payment = await uow.payments.get(payment_id)
            if payment is None or payment.status != PaymentStatus.SUCCEEDED:
                reason = "PAYMENT_NOT_FOUND" if payment is None else "PAYMENT_NOT_SUCCEEDED"
                return await self._register_failed(uow, refund, reason)  # sin llamar a la pasarela
            if not await uow.refunds.add(refund):
                if await uow.refunds.get(refund_id) is not None:
                    return False  # otro mensaje con el mismo refund_id: sin segundo reembolso ni segundo evento
                # Otro refund del mismo pago ya está activo (por ejemplo, en paralelo): un solo reembolso por pago.
                return await self._register_failed(uow, refund, "REFUND_ALREADY_REQUESTED")

        await self._execute(refund_id)  # pasos 2 y 3
        return True

    async def resume_pending(self, limit: int = 50) -> int:
        """Retoma los refunds PENDING que ya vencieron (gracia o backoff). Devuelve cuántos terminaron con resultado."""
        async with self._uow_factory() as uow:
            pending = await uow.refunds.list_due(self._clock.now(), self._grace, limit)
        done = 0
        for refund in pending:
            if await self._execute(refund.refund_id):
                done += 1
        return done

    async def run_forever(self, stop: asyncio.Event, interval: float = 10.0) -> None:
        while not stop.is_set():
            try:
                await self.resume_pending()
            except Exception:  # noqa: BLE001 - el bucle no debe morir por una falla transitoria
                logger.exception("Falló una corrida de reintento de reembolsos pendientes")
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except TimeoutError:
                pass

    async def _execute(self, refund_id: uuid.UUID) -> bool:
        """Pasos 2 y 3 de un refund PENDING. True si quedó resuelto; False si sigue pendiente o ya estaba resuelto."""
        async with self._uow_factory() as uow:
            refund = await uow.refunds.get(refund_id)
            payment = await uow.payments.get(refund.payment_id) if refund else None
        if refund is None or refund.status != RefundStatus.PENDING or payment is None:
            return False

        try:  # paso 2: fuera de transacción, idempotente por refund_id
            result = await asyncio.wait_for(
                self._gateway.refund(
                    refund_id=str(refund_id),
                    idempotency_key=payment.idempotency_key,
                    amount_minor=payment.amount.amount_minor,
                ),
                timeout=self._timeout_s,
            )
        except Exception:  # noqa: BLE001 - timeout o error de la pasarela: el refund queda PENDING y se reintenta
            await self._record_failed_attempt(refund_id)
            return False

        async with self._uow_factory() as uow:  # paso 3
            refund = await uow.refunds.get(refund_id, for_update=True)  # evita que dos instancias apliquen el resultado
            if refund.status != RefundStatus.PENDING:
                return False
            if not result.success:
                await self._fail(uow, refund, result.reason or "GATEWAY_REJECTED")
                return True
            payment = await uow.payments.get(refund.payment_id)
            if payment.status == PaymentStatus.SUCCEEDED:
                expected_version = payment.version
                payment.transition_to(PaymentStatus.REFUNDED)
                await uow.payments.save(payment, expected_version)
            await uow.refunds.save(refund.complete())
            await uow.outbox.add(
                "payments.refund.completed.v1",
                str(refund.payment_id),
                {"payment_id": str(refund.payment_id), "refund_id": str(refund_id)},
            )
        return True

    async def _record_failed_attempt(self, refund_id: uuid.UUID) -> None:
        """Suma un intento fallido y programa el próximo con backoff exponencial y techo. No marca el refund FAILED."""
        async with self._uow_factory() as uow:
            refund = await uow.refunds.get(refund_id, for_update=True)
            if refund is None or refund.status != RefundStatus.PENDING:
                return
            refund = refund.after_failed_attempt(self._clock.now(), self._resume_after_s, self._retry_cap_s)
            await uow.refunds.save(refund)
        if refund.attempts > self._alert_after:
            logger.error(
                "ALERTA: el reembolso %s lleva %s intentos fallidos contra la pasarela (próximo: %s); sigue PENDING",
                refund_id, refund.attempts, refund.next_attempt_at,
            )
        else:
            logger.warning(
                "La pasarela no confirmó el reembolso %s (intento %s); próximo reintento: %s",
                refund_id, refund.attempts, refund.next_attempt_at,
            )

    @staticmethod
    async def _register_failed(uow: UnitOfWork, refund: Refund, reason: str) -> bool:
        """Registra directamente un refund FAILED con su evento. False si el refund_id ya existía (duplicado)."""
        failed = refund.fail(reason)
        if not await uow.refunds.add(failed):
            return False
        await RefundService._publish_failed(uow, failed, reason)
        return True

    @staticmethod
    async def _fail(uow: UnitOfWork, refund: Refund, reason: str) -> None:
        failed = refund.fail(reason)
        await uow.refunds.save(failed)
        await RefundService._publish_failed(uow, failed, reason)

    @staticmethod
    async def _publish_failed(uow: UnitOfWork, refund: Refund, reason: str) -> None:
        await uow.outbox.add(
            "payments.refund.failed.v1",
            str(refund.payment_id),
            {"payment_id": str(refund.payment_id), "refund_id": str(refund.refund_id), "reason": reason},
        )
