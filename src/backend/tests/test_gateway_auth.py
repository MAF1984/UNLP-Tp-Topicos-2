"""Tarea 11.1: autenticación del Gateway (fail closed) y adaptador de desarrollo (hasta que Identity valide JWT, ADR 010)."""

import uuid

import pytest

from app.application.ports import AuthenticatorPort
from app.domain.errors import Unauthenticated
from app.domain.models import Identity, Role

USER = str(uuid.uuid4())


def test_por_defecto_no_se_autentica_a_nadie():
    """GIVEN GATEWAY_AUTH_MODE sin definir (o none) WHEN se construye el autenticador THEN rechaza todo: falla cerrado"""
    from app.infrastructure.adapters.authenticators import build_authenticator

    for mode in (None, "none"):
        authenticator = build_authenticator(mode)
        assert isinstance(authenticator, AuthenticatorPort)
        for header in (None, f"Bearer dev:{USER}:CUSTOMER"):
            with pytest.raises(Unauthenticated):
                authenticator.authenticate(header)


def test_el_modo_dev_acepta_un_bearer_dev_con_usuario_y_rol():
    """
    GIVEN GATEWAY_AUTH_MODE=dev (SOLO desarrollo: no valida ninguna firma)
    WHEN llega Authorization: Bearer dev:<uuid>:<ROL>
    THEN devuelve esa identidad; un token mal formado, un UUID inválido o un rol desconocido dan Unauthenticated
    """
    from app.infrastructure.adapters.authenticators import build_authenticator

    authenticator = build_authenticator("dev")
    assert authenticator.authenticate(f"Bearer dev:{USER}:CUSTOMER") == Identity(USER, Role.CUSTOMER)
    assert authenticator.authenticate(f"bearer dev:{USER}:ADMIN") == Identity(USER, Role.ADMIN)
    for bad in (None, "", "Basic abc", "Bearer eyJhbGciOi.fake.jwt", f"Bearer dev:{USER}", "Bearer dev:no-uuid:CUSTOMER",
                f"Bearer dev:{USER}:SUPERUSER"):
        with pytest.raises(Unauthenticated):
            authenticator.authenticate(bad)


def test_un_modo_invalido_falla_al_arrancar():
    """GIVEN GATEWAY_AUTH_MODE=jwt (aún no soportado) WHEN se construye el autenticador THEN ValueError (no se arranca mal configurado)"""
    from app.infrastructure.adapters.authenticators import build_authenticator

    with pytest.raises(ValueError):
        build_authenticator("jwt")


def test_el_valor_de_identidad_valida_el_user_id():
    """GIVEN un user_id que no es UUID WHEN se crea Identity THEN ValueError (el sub del JWT es un UUID, D2)"""
    with pytest.raises(ValueError):
        Identity("juan", Role.CUSTOMER)


def test_arrancar_en_modo_dev_loguea_un_warning_y_en_none_no(caplog):
    """
    GIVEN GATEWAY_AUTH_MODE=dev (no valida firmas) y otro con none
    WHEN se construye el autenticador al arrancar
    THEN dev deja un WARNING que lo dice explícitamente; none no loguea ninguno
    """
    import logging

    from app.infrastructure.adapters.authenticators import build_authenticator

    with caplog.at_level(logging.WARNING, logger="gateway.auth"):
        build_authenticator("none")
        assert [r for r in caplog.records if r.levelno == logging.WARNING] == []
        build_authenticator("dev")
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "GATEWAY_AUTH_MODE=dev" in warnings[0].getMessage()
    assert "SOLO desarrollo" in warnings[0].getMessage()
