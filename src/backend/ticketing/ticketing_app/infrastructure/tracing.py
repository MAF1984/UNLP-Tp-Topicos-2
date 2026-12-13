from contextvars import ContextVar

# Identificadores de correlación del request en curso (ADR 005 & ADR 013).
# El Outbox usa `trace_id_var` (32 hex del header W3C traceparent) como `trace_id` del evento.
trace_id_var: ContextVar[str | None] = ContextVar("trace_id", default=None)
request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
traceparent_var: ContextVar[str | None] = ContextVar("traceparent", default=None)
