"""Métricas Prometheus del Waiting Room (design D10), con un registro propio por aplicación."""

from prometheus_client import CollectorRegistry, Counter, Gauge, generate_latest


class Metrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.requests = Counter(
            "waiting_room_requests_total", "Solicitudes por ruta y estado", ["route", "status"], registry=self.registry
        )
        by_event = {"labelnames": ["event"], "registry": self.registry}
        self.queue_length = Gauge("waiting_room_queue_length", "Personas esperando por evento", **by_event)
        self.active = Gauge("waiting_room_active", "Compradores activos (token vigente) por evento", **by_event)
        self.admitted = Counter("waiting_room_admitted_total", "Admisiones por evento", **by_event)
        self.abandoned = Counter(
            "waiting_room_abandoned_total", "Posiciones liberadas por falta de presencia", **by_event
        )

    def render(self) -> bytes:
        return generate_latest(self.registry)
