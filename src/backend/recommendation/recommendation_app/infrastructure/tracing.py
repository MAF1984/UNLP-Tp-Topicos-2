"""ContextVars de correlación de trazas y métricas de LLM por solicitud (ADR 005 & ADR 013)."""

from contextvars import ContextVar

trace_id_var: ContextVar[str | None] = ContextVar("reco_trace_id", default=None)
request_id_var: ContextVar[str | None] = ContextVar("reco_request_id", default=None)
traceparent_var: ContextVar[str | None] = ContextVar("reco_traceparent", default=None)
llm_ms_var: ContextVar[float] = ContextVar("reco_llm_ms", default=0.0)
llm_tokens_var: ContextVar[int] = ContextVar("reco_llm_tokens", default=0)
