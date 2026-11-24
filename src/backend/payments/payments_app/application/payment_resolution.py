from payments_app.application.ports import ChargeResult, GatewayStatus, UnitOfWork
from payments_app.domain.payment import Payment, PaymentStatus


async def apply_gateway_result(uow: UnitOfWork, payment: Payment, result: ChargeResult) -> bool:
    """Lleva el pago a SUCCEEDED o FAILED y registra el evento en el Outbox, en la misma transacción.

    Es el único camino de resolución: lo usan la respuesta síncrona de la pasarela, el job de UNKNOWN y el webhook.
    Devuelve False si el resultado todavía es PENDING (no hay nada que aplicar).
    """
    if result.status == GatewayStatus.PENDING:
        return False
    expected_version = payment.version
    succeeded = result.status == GatewayStatus.SUCCEEDED
    payment.transition_to(
        PaymentStatus.SUCCEEDED if succeeded else PaymentStatus.FAILED, gateway_ref=result.gateway_ref
    )
    await uow.payments.save(payment, expected_version)
    payload = {
        "payment_id": str(payment.payment_id),
        "order_id": str(payment.order_id),
        "amount_minor": payment.amount.amount_minor,
        "currency": payment.amount.currency,
    }
    if succeeded:
        await uow.outbox.add(
            "payments.payment.succeeded.v1", str(payment.payment_id), {**payload, "gateway_ref": payment.gateway_ref}
        )
    else:
        await uow.outbox.add("payments.payment.failed.v1", str(payment.payment_id), {**payload, "reason": "REJECTED"})
    return True
