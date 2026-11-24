import os
from dataclasses import dataclass

BEHAVIORS = ("success", "reject", "timeout", "late_confirmation")
RESOLUTIONS = ("succeeded", "failed")


@dataclass(frozen=True)
class GatewaySettings:
    """Configuración de la pasarela mock y de las confirmaciones (D11), leída de variables de entorno."""

    behavior: str = "success"
    timeout_resolves_to: str = "succeeded"
    timeout_s: float = 5.0
    late_delay_s: float = 2.0
    webhook_secret: str = "dev-webhook-secret"
    refund_resume_after_s: float = 30.0
    refund_retry_cap_s: float = 300.0

    def __post_init__(self):
        if self.behavior not in BEHAVIORS:
            raise ValueError(f"MOCK_GATEWAY_BEHAVIOR inválido: {self.behavior!r} (opciones: {', '.join(BEHAVIORS)})")
        if self.timeout_resolves_to not in RESOLUTIONS:
            raise ValueError(f"MOCK_TIMEOUT_RESOLVES_TO inválido: {self.timeout_resolves_to!r}")

    @classmethod
    def from_env(cls) -> "GatewaySettings":
        return cls(
            behavior=os.getenv("MOCK_GATEWAY_BEHAVIOR", "success"),
            timeout_resolves_to=os.getenv("MOCK_TIMEOUT_RESOLVES_TO", "succeeded"),
            timeout_s=float(os.getenv("GATEWAY_TIMEOUT_S", "5")),
            late_delay_s=float(os.getenv("MOCK_LATE_DELAY_S", "2")),
            webhook_secret=os.getenv("GATEWAY_WEBHOOK_SECRET", "dev-webhook-secret"),
            refund_resume_after_s=float(os.getenv("REFUND_RESUME_AFTER_S", "30")),
            refund_retry_cap_s=float(os.getenv("REFUND_RETRY_CAP_S", "300")),
        )
