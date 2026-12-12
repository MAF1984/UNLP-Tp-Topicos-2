"""GET /health y GET /metrics (interno): salud del proceso y métricas Prometheus."""

from flask import Blueprint, jsonify

from web_app.observability import metrics_response

bp = Blueprint("health", __name__)


@bp.get("/health")
def health():
    return jsonify({"status": "ok", "service": "web"})


@bp.get("/metrics")
def metrics():
    return metrics_response()
