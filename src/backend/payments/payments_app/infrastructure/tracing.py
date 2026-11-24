from contextvars import ContextVar

# X-Request-ID del request en curso; el Outbox lo guarda como `trace_id` del evento (D9, ADR 005).
trace_id_var: ContextVar[str | None] = ContextVar("trace_id", default=None)
