"""Acceso a las dependencias de la app desde los blueprints."""

from flask import current_app

from web_app.ports import GatewayPort


def get_gateway() -> GatewayPort:
    return current_app.extensions["gateway"]
