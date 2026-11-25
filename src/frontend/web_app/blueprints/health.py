"""GET /health: indica que el proceso vive; no depende del Gateway ni de Redis."""

from flask import Blueprint, jsonify

bp = Blueprint("health", __name__)


@bp.get("/health")
def health():
    return jsonify({"status": "ok", "service": "web"})
