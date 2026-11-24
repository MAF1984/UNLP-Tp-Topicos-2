import asyncio
import logging
import random
from collections.abc import Callable
from datetime import timedelta

from ticketing_app.application.order_failure import fail_pending_order
from ticketing_app.application.ports import Clock, PaymentsClient, UnitOfWork
from ticketing_app.domain.errors import PaymentsCallFailed, PaymentsRejected, PaymentsUnavailable, StaleVersion
from ticketing_app.domain.order import Order
from ticketing_app.domain.payment_retry import LEASE_SECONDS, retry_delay_s

logger = logging.getLogger("ticketing.payment_retry")


class PaymentRetryService:
    """Reintento acotado del inicio de pago (D7): hasta 3 reintentos después del intento inicial, con la misma
    `Idempotency-Key` (= order_id), así Payments responde 200 con el pago existente si el intento anterior sí lo creó.

    Cada corrida son cuatro pasos y ninguna transacción abarca la llamada a Payments:
    1. Consulta del breaker (sin transacción). Si está abierto, reprograma los reintentos vencidos al fin de la apertura
       sin reclamar ni consumir intento.
    2. *Claim* en una transacción corta (FOR UPDATE SKIP LOCKED): suma un intento y adelanta
       `next_payment_attempt_at` como lease; commit. Dos instancias no reclaman la misma orden y, si el proceso muere,
       el lease vence y la orden vuelve a ser elegible.
    3. Llamada a Payments fuera de transacción.
    4. Segunda transacción corta: guarda el `payment_id` o programa el siguiente reintento con backoff (2, 4, 8 s
       ±25 %); un rechazo 4xx definitivo falla la orden.
    Se reintentan solo órdenes PENDING_PAYMENT sin pago, con hold HELD y vigente.
    """

    def __init__(
        self,
        uow_factory: Callable[[], UnitOfWork],
        payments: PaymentsClient,
        clock: Clock,
        rng: random.Random | None = None,
        batch_size: int = 20,
    ):
        self._uow_factory = uow_factory
        self._payments = payments
        self._clock = clock
        self._rng = rng or random.Random()
        self._batch_size = batch_size

    async def run_once(self) -> int:
        try:  # 1) consulta del breaker
            await self._payments.ensure_available()
        except PaymentsUnavailable as error:
            now = self._clock.now()
            async with self._uow_factory() as uow:
                await uow.orders.defer_payment_retries(now, now + timedelta(seconds=error.retry_after))
            return 0

        async with self._uow_factory() as uow:  # 2) claim con lease
            claimed = await uow.orders.claim_payment_retries(
                self._clock.now(), timedelta(seconds=LEASE_SECONDS), self._batch_size
            )
        for order in claimed:
            await self._attempt(order)
        return len(claimed)

    async def _attempt(self, order: Order) -> None:
        try:  # 3) fuera de toda transacción
            result = await self._payments.create_payment(
                order_id=str(order.order_id), amount_minor=order.total.amount_minor, currency=order.total.currency
            )
        except PaymentsUnavailable as error:  # el breaker se abrió justo ahora: no se consume el intento
            async with self._uow_factory() as uow:
                await uow.orders.release_payment_attempt(
                    order.order_id, self._clock.now() + timedelta(seconds=error.retry_after)
                )
            return
        except PaymentsRejected as error:  # rechazo definitivo: la orden falla y no se reintenta más
            detail = f"{error.status} {error.upstream_code}".strip() if error.upstream_code else str(error.status)
            await fail_pending_order(self._uow_factory, order.order_id, "PAYMENTS_REJECTED", detail)
            return
        except PaymentsCallFailed:  # 4) siguiente reintento con backoff, o ninguno si se agotaron
            delay = retry_delay_s(order.payment_attempts, self._rng)
            at = self._clock.now() + timedelta(seconds=delay) if delay is not None else None
            logger.warning("Reintento %s de la orden %s falló; próximo: %s", order.payment_attempts, order.order_id, at)
            async with self._uow_factory() as uow:
                await uow.orders.schedule_payment_retry(order.order_id, at)
            return

        for _ in range(3):  # 4) guardar el payment_id (un StaleVersion se resuelve releyendo)
            try:
                async with self._uow_factory() as uow:
                    stored = await uow.orders.get(order.order_id)
                    expected_version = stored.version
                    stored.register_payment(result["payment_id"])
                    await uow.orders.save(stored, expected_version)
                return
            except StaleVersion:
                continue

    async def run_forever(self, stop: asyncio.Event, interval: float = 1.0) -> None:
        while not stop.is_set():
            try:
                await self.run_once()
            except Exception:  # noqa: BLE001 - el bucle no debe morir por una falla transitoria
                logger.exception("Falló una corrida del reintento de pagos")
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except TimeoutError:
                pass
