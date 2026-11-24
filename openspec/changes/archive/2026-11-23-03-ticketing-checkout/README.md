# 03-ticketing-checkout

Compra idempotente en Ticketing: holds con TTL (asientos con índice único parcial, zonas con decremento atómico), Idempotency-Key en PostgreSQL, saga orquestada con Outbox/inbox hacia un servicio Payments con adaptador mock configurable (éxito, rechazo, timeout, confirmación tardía) y Circuit Breaker, con compensación por pago fallido o tardío. Tests de concurrencia e idempotencia primero (TDD).
